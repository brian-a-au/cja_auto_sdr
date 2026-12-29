"""Parallel API data fetching for CJA Auto SDR."""

from __future__ import annotations

import threading
import time
from collections.abc import Callable
from concurrent.futures import Future, ThreadPoolExecutor, as_completed
from dataclasses import dataclass, replace
from functools import partial
from typing import TYPE_CHECKING, Any, Never, TypeVar

import cjapy
import pandas as pd
from tqdm import tqdm

from cja_auto_sdr.api.resilience import (
    CircuitBreaker,
    _extract_http_status_code_from_result,
    _is_upstream_failure_payload,
    make_api_call_with_retry,
)
from cja_auto_sdr.api.tuning import APIWorkerTuner
from cja_auto_sdr.core.config import APITuningConfig
from cja_auto_sdr.core.constants import TQDM_BAR_FORMAT
from cja_auto_sdr.core.discovery_payloads import (
    PayloadKind,
    assess_component_payload,
    assess_dataview_lookup_payload,
)
from cja_auto_sdr.core.exceptions import CircuitBreakerOpen, error_text
from cja_auto_sdr.core.perf import PerformanceTracker
from cja_auto_sdr.core.pools import cancel_on_error

if TYPE_CHECKING:
    from cjapy.connector import AdobeRequest

    from cja_auto_sdr.core.api_types import DataViewPayload
    from cja_auto_sdr.core.logging import AnyLogger

API_FETCH_TASK_COUNT = 3  # metrics + dimensions + dataview

# Component list endpoints whose cjapy wrappers turn API error bodies into empty
# DataFrames (``pd.DataFrame(res.get("content", []))``). Maps component label to
# the cjapy method name.
_VALIDATED_COMPONENT_METHODS: dict[str, str] = {"metrics": "getMetrics", "dimensions": "getDimensions"}
T = TypeVar("T")
_PAGE_ERROR_KEYS = frozenset({"error", "errorcode", "error_code", "errordescription", "error_description"})


class ComponentFetchFailure(dict[str, Any]):
    """Canonical error payload for a component list fetch the API rejected.

    A ``dict`` so the retry/circuit-breaker layer can still read ``statusCode``
    and the generic payload classifiers see an explicit ``error`` key.
    """

    @property
    def reason(self) -> str:
        return str(self.get("reason", "error_payload"))

    @property
    def message(self) -> str:
        return str(self.get("message", ""))


class _ComponentPageError(Exception):
    """Internal signal raised from inside cjapy's pagination loop."""

    def __init__(self, failure: ComponentFetchFailure):
        super().__init__(failure.message)
        self.failure = failure


def _component_page_failure(page: object, *, component: str, data_view_id: str) -> ComponentFetchFailure | None:
    """Return a failure payload when a raw component page is not a valid list response."""
    reason = ""
    detail = ""
    error_code: Any = None
    status_code: int | None = None

    if not isinstance(page, dict):
        reason = "non_mapping_page"
        detail = f"unexpected {type(page).__name__} response"
    else:
        lowered = {str(key).strip().casefold(): value for key, value in page.items()}
        error_code = lowered.get("errorcode", lowered.get("error_code"))
        status_code = _extract_http_status_code_from_result(page)
        detail = str(
            lowered.get("message")
            or lowered.get("errordescription")
            or lowered.get("error_description")
            or lowered.get("error")
            or "",
        )
        content = page.get("content")
        if any(lowered[key] not in (None, "", [], {}) for key in _PAGE_ERROR_KEYS & set(lowered)):
            reason = "error_payload"
        elif status_code is not None and status_code >= 400:
            reason = "http_status"
        elif not isinstance(content, list):
            reason = "missing_content"
            detail = detail or "response has no 'content' list"
        else:
            for index, row in enumerate(content):
                row_id = row.get("id") if isinstance(row, dict) else None
                if not isinstance(row_id, str) or not row_id.strip():
                    reason = "row_missing_id"
                    detail = f"row {index} has no non-empty string 'id'"
                    break

    if not reason:
        return None

    parts = []
    if status_code is not None:
        parts.append(f"HTTP {status_code}")
    if error_code is not None:
        parts.append(f"errorCode {error_code}")
    if detail:
        parts.append(detail)
    message = f"{component} fetch failed for data view {data_view_id}: {'; '.join(parts) or reason}"
    failure = ComponentFetchFailure(
        error=message,
        message=message,
        reason=reason,
        endpoint=component,
        dataViewId=data_view_id,
    )
    if error_code is not None:
        failure["errorCode"] = error_code
    if status_code is not None:
        failure["statusCode"] = status_code
    return failure


class _ValidatingConnector:
    """Connector proxy that validates every raw component page cjapy requests."""

    def __init__(self, connector: AdobeRequest, *, component: str, data_view_id: str):
        self._connector = connector
        self._component = component
        self._data_view_id = data_view_id

    def getData(self, *args: Any, **kwargs: Any) -> Any:  # noqa: ANN401  # the same signature as cjapy
        # cja-rule: allow CJA001 make_api_call_with_retry wraps the whole component call
        page = self._connector.getData(*args, **kwargs)
        failure = _component_page_failure(page, component=self._component, data_view_id=self._data_view_id)
        if failure is not None:
            raise _ComponentPageError(failure)
        return page

    def __getattr__(self, name: str) -> Any:  # noqa: ANN401  # any attribute of any object
        return getattr(self._connector, name)


class _ValidatingClientView:
    """Read-through view of a cjapy client that swaps in a validating connector."""

    def __init__(self, cja: cjapy.CJA, connector: _ValidatingConnector):
        self._cja = cja
        self.connector = connector

    def __getattr__(self, name: str) -> Any:  # noqa: ANN401  # any attribute of any object
        return getattr(self._cja, name)


def _native_cjapy_method(cja: object, method_name: str) -> Callable[..., Any] | None:
    """Return cjapy's own (unpatched) method function when ``cja`` is a real client."""
    native_cls = getattr(cjapy, "CJA", None)
    if not isinstance(native_cls, type) or not isinstance(cja, native_cls):
        return None
    native_func: Callable[..., Any] | None = getattr(native_cls, method_name, None)
    if native_func is None:
        return None
    bound = getattr(cja, method_name, None)
    if getattr(bound, "__func__", None) is not native_func:
        return None
    connector = getattr(cja, "connector", None)
    if not callable(getattr(connector, "getData", None)):
        return None
    return native_func


def start_background_call(fn: Callable[..., Any], *args: Any, **kwargs: Any) -> Future[Any]:
    """Run ``fn`` on a daemon thread and return a Future for its outcome.

    Unlike a ThreadPoolExecutor, a daemon thread is not joined at interpreter exit, so a caller
    interrupted by Ctrl+C is not held up by the in-flight call.
    """
    future: Future[Any] = Future()

    def _run() -> None:
        try:
            future.set_result(fn(*args, **kwargs))
        except BaseException as exc:  # noqa: BLE001 - the future carries every error to its reader
            future.set_exception(exc)

    threading.Thread(target=_run, name="cja-background-call", daemon=True).start()
    return future


def fetch_component_payload(
    cja: cjapy.CJA,
    component: str,
    data_view_id: str,
    *,
    inclType: object = True,
    full: bool = True,
    expansion: str | None = None,
) -> pd.DataFrame | ComponentFetchFailure:
    """Fetch metrics or dimensions, surfacing API error bodies as failures.

    For a real ``cjapy.CJA`` client this runs cjapy's own method (same params,
    pagination, and DataFrame construction) over a connector proxy that validates
    every raw page. An error body, a page without a ``content`` list, or a row
    without an ``id`` returns a :class:`ComponentFetchFailure` instead of an empty
    DataFrame. A genuine ``content: []`` still yields an empty DataFrame.

    When ``expansion`` is set on a real client, it replaces ``full``: the
    component list is paged directly with ``params={"page": n, "expansion":
    expansion}`` (plus ``includeType`` when ``inclType == "hidden"``, as cjapy
    does) instead of cjapy's fixed ``full=True`` expansion list, so callers can
    request only the fields they read. Pages go through the same validating connector, and the
    result is a DataFrame or a :class:`ComponentFetchFailure` as above.

    Any other client (test doubles, patched methods) is called directly and its
    result returned unchanged for the existing payload classifiers. Such clients
    ignore ``expansion``.
    """
    method_name = _VALIDATED_COMPONENT_METHODS.get(component)
    if method_name is None:
        raise ValueError(f"Unsupported component for validated fetch: {component!r}")

    native_func = _native_cjapy_method(cja, method_name)
    if native_func is None:
        payload: pd.DataFrame = getattr(cja, method_name)(data_view_id, inclType=inclType, full=full)
        return payload

    view = _ValidatingClientView(
        cja,
        _ValidatingConnector(cja.connector, component=component, data_view_id=data_view_id),
    )
    try:
        if expansion is None:
            rows: pd.DataFrame = native_func(view, data_view_id, inclType=inclType, full=full)
            return rows
        return _fetch_component_pages(view, component, data_view_id, inclType=inclType, expansion=expansion)
    except _ComponentPageError as exc:
        return exc.failure


def _fetch_component_pages(
    view: _ValidatingClientView,
    component: str,
    data_view_id: str,
    *,
    inclType: object,
    expansion: str,
) -> pd.DataFrame:
    """Page a component list with a caller-chosen expansion, mirroring cjapy's loop."""
    path = f"{view.endpoint}/data/dataviews/{data_view_id}/{component}"
    params: dict[str, Any] = {"page": 0, "expansion": expansion}
    if inclType == "hidden":
        params["includeType"] = "hidden"
    rows: list[Any] = []
    while True:
        # cja-rule: allow CJA001 make_api_call_with_retry wraps the whole component call
        page = view.connector.getData(path, params=dict(params))
        rows += page.get("content", [])
        # Same stop rule as cjapy's loop: continue only on an explicit ``lastPage: false``.
        if page.get("lastPage", True) is not False:
            break
        params["page"] += 1
    return pd.DataFrame(rows)


@dataclass(frozen=True, slots=True)
class ComponentFetchOutcome:
    """Pure classification result for a cjapy component payload."""

    frame: pd.DataFrame
    status: str
    reason: str
    error_message: str
    item_count: int | None


def classify_component_payload(payload: object) -> ComponentFetchOutcome:
    """Classify a cjapy component payload into a fetch outcome."""
    if isinstance(payload, ComponentFetchFailure):
        return ComponentFetchOutcome(
            frame=pd.DataFrame(),
            status="failed",
            reason=payload.reason,
            error_message=payload.message,
            item_count=None,
        )

    if isinstance(payload, pd.DataFrame):
        if payload.empty:
            return ComponentFetchOutcome(
                frame=pd.DataFrame(),
                status="empty",
                reason="empty_response",
                error_message="",
                item_count=0,
            )
        return ComponentFetchOutcome(
            frame=payload,
            status="success",
            reason="dataframe",
            error_message="",
            item_count=len(payload),
        )

    assessment = assess_component_payload(payload)
    if assessment.kind is PayloadKind.DATA:
        frame = pd.DataFrame(assessment.rows)
        return ComponentFetchOutcome(
            frame=frame,
            status="success",
            reason=assessment.reason,
            error_message="",
            item_count=len(frame),
        )

    if assessment.kind is PayloadKind.EMPTY:
        return ComponentFetchOutcome(
            frame=pd.DataFrame(),
            status="empty",
            reason=assessment.reason or "empty_response",
            error_message="",
            item_count=0,
        )

    error_detail = ""
    if isinstance(payload, dict):
        error_detail = str(payload.get("message") or payload.get("error") or "")
        status_code = payload.get("statusCode") or payload.get("status_code")
        if status_code is not None:
            error_detail = f"{status_code}: {error_detail}" if error_detail else f"status {status_code}"

    return ComponentFetchOutcome(
        frame=pd.DataFrame(),
        status="failed",
        reason=assessment.reason or f"{assessment.kind.value}_payload",
        error_message=error_detail or f"{assessment.kind.value} payload shape",
        item_count=None,
    )


@dataclass(frozen=True, slots=True)
class EndpointFetchStatus:
    """Outcome metadata for a single API endpoint fetch."""

    endpoint: str
    status: str
    reason: str = ""
    error_message: str = ""
    item_count: int | None = None


class ParallelAPIFetcher:
    """Fetch multiple API endpoints in parallel using threading.

    Supports optional API auto-tuning and circuit breaker protection.

    Args:
        cja: CJA API client
        logger: Logger instance
        perf_tracker: Performance tracker for timing metrics
        max_workers: Maximum parallel workers (default: 3)
        quiet: Suppress progress output (default: False)
        tuning_config: Optional API worker auto-tuning configuration
        circuit_breaker: Optional circuit breaker for failure protection
    """

    def __init__(
        self,
        cja: cjapy.CJA,
        logger: AnyLogger,
        perf_tracker: PerformanceTracker,
        max_workers: int = 3,
        quiet: bool = False,
        tuning_config: APITuningConfig | None = None,
        circuit_breaker: CircuitBreaker | None = None,
    ):
        self.cja = cja
        self.logger = logger
        self.perf_tracker = perf_tracker
        self.max_workers = max_workers
        self.quiet = quiet
        self.circuit_breaker = circuit_breaker
        self._fetch_status_lock = threading.Lock()
        self._last_fetch_statuses: dict[str, EndpointFetchStatus] = {}
        self._reset_fetch_statuses()

        # Initialize API tuner if config provided
        self.tuner: APIWorkerTuner | None = None
        if tuning_config is not None:
            # Each fetch cycle emits one timing per API task. Clamp the window so
            # auto-tuning can make at least one decision per data view run.
            effective_window = max(1, min(tuning_config.sample_window, API_FETCH_TASK_COUNT))
            effective_config = tuning_config
            if effective_window != tuning_config.sample_window:
                effective_config = replace(tuning_config, sample_window=effective_window)
                self.logger.debug(
                    "API tuner sample_window clamped from %s to %s for per-data-view fetch cycle",
                    tuning_config.sample_window,
                    effective_window,
                )

            self.tuner = APIWorkerTuner(config=effective_config, initial_workers=max_workers, logger=logger)
            # Use tuner's worker count as effective max
            self.max_workers = self.tuner.current_workers

    def _reset_fetch_statuses(self) -> None:
        with self._fetch_status_lock:
            self._last_fetch_statuses = {
                endpoint: EndpointFetchStatus(endpoint=endpoint, status="pending")
                for endpoint in ("metrics", "dimensions", "dataview")
            }

    def _record_fetch_status(
        self,
        endpoint: str,
        status: str,
        *,
        reason: str = "",
        error_message: str = "",
        item_count: int | None = None,
    ) -> None:
        with self._fetch_status_lock:
            self._last_fetch_statuses[endpoint] = EndpointFetchStatus(
                endpoint=endpoint,
                status=status,
                reason=reason,
                error_message=error_message,
                item_count=item_count,
            )

    def get_fetch_statuses(self) -> dict[str, EndpointFetchStatus]:
        """Return the most recent per-endpoint fetch outcomes."""
        with self._fetch_status_lock:
            return dict(self._last_fetch_statuses)

    def fetch_all_data(self, data_view_id: str) -> tuple[pd.DataFrame, pd.DataFrame, DataViewPayload | dict[str, Any]]:
        """
        Fetch metrics, dimensions, and data view info in parallel

        Returns:
            Tuple of (metrics_df, dimensions_df, dataview_info)
        """
        self.logger.info("Starting parallel data fetch operations...")
        self.perf_tracker.start("Parallel API Fetch")
        self._reset_fetch_statuses()

        results: dict[str, Any] = {"metrics": None, "dimensions": None, "dataview": None}

        errors: dict[str, str] = {}

        # Define fetch tasks
        tasks: dict[str, Callable[[], Any]] = {
            "metrics": lambda: self._fetch_metrics(data_view_id),
            "dimensions": lambda: self._fetch_dimensions(data_view_id),
            "dataview": lambda: self._fetch_dataview_info(data_view_id),
        }

        # Execute tasks in parallel using ThreadPoolExecutor
        with cancel_on_error(ThreadPoolExecutor(max_workers=self.max_workers)) as executor:
            # Submit all tasks
            future_to_name = {executor.submit(task): name for name, task in tasks.items()}

            # Collect results as they complete with progress indicator
            with tqdm(
                total=len(tasks),
                desc="Fetching API data",
                unit="item",
                bar_format=TQDM_BAR_FORMAT,
                leave=False,
                disable=self.quiet or None,  # None: no bar when the stream is not a terminal
            ) as pbar:
                for future in as_completed(future_to_name):
                    task_name = future_to_name[future]
                    try:
                        results[task_name] = future.result()
                        task_status = self.get_fetch_statuses().get(task_name)
                        if task_status is not None and task_status.status == "failed":
                            detail = task_status.error_message or task_status.reason or "unknown failure"
                            errors[task_name] = detail
                            pbar.set_postfix_str(f"\u2717 {task_name}", refresh=True)
                            self.logger.error("\u2717 %s fetch failed: %s", task_name.capitalize(), detail)
                        elif task_status is not None and task_status.status == "empty":
                            pbar.set_postfix_str(f"\u2205 {task_name}", refresh=True)
                            self.logger.warning("\u2205 %s fetch returned no components", task_name.capitalize())
                        else:
                            pbar.set_postfix_str(f"\u2713 {task_name}", refresh=True)
                            self.logger.info("\u2713 %s fetch completed", task_name.capitalize())
                    except Exception as e:  # noqa: BLE001 - per-task boundary for heterogeneous worker failures
                        results[task_name] = None  # A failed task has no result, also when only its status failed.
                        errors[task_name] = error_text(e)
                        self._record_fetch_status(
                            task_name,
                            "failed",
                            reason="future_exception",
                            error_message=error_text(e),
                        )
                        pbar.set_postfix_str(f"\u2717 {task_name}", refresh=True)
                        self.logger.error("\u2717 %s fetch failed: %s", task_name.capitalize(), error_text(e))
                    pbar.update(1)

        self.perf_tracker.end("Parallel API Fetch")

        # Log summary
        success_count = sum(1 for status in self.get_fetch_statuses().values() if status.status == "success")
        self.logger.info("Parallel fetch complete: %s/3 successful", success_count)

        if errors:
            self.logger.warning("Errors encountered: %s", list(errors.keys()))

        # Return results with proper None checking for DataFrames
        metrics_result = results.get("metrics")
        dimensions_result = results.get("dimensions")
        dataview_result = results.get("dataview")

        # Handle DataFrame None checks properly
        if metrics_result is None or (isinstance(metrics_result, pd.DataFrame) and metrics_result.empty):
            metrics_result = pd.DataFrame()

        if dimensions_result is None or (isinstance(dimensions_result, pd.DataFrame) and dimensions_result.empty):
            dimensions_result = pd.DataFrame()

        if dataview_result is None:
            lookup_error = errors.get("dataview")
            dataview_result = (
                self._build_lookup_failure_payload(data_view_id, reason="future_exception", error_message=lookup_error)
                if lookup_error
                else {}
            )

        return metrics_result, dimensions_result, dataview_result

    def _timed_api_call(self, api_func: Callable[[], T], *args: Never, operation_name: str, **kwargs: Never) -> T:
        """
        Execute an API call with timing for auto-tuning.

        Wraps make_api_call_with_retry with timing measurement and tuner feedback.
        Only records timing on successful calls so retries don't inflate metrics.
        """
        start_time = time.perf_counter()
        result = make_api_call_with_retry(
            api_func,
            *args,
            logger=self.logger,
            operation_name=operation_name,
            circuit_breaker=self.circuit_breaker,
            **kwargs,
        )
        # Record response time only on success to avoid retry delays/error payloads inflating metrics.
        if self.tuner is not None and not _is_upstream_failure_payload(result):
            duration_ms = (time.perf_counter() - start_time) * 1000
            new_workers = self.tuner.record_response_time(duration_ms)
            if new_workers is not None:
                self.max_workers = new_workers
        return result

    def _normalize_component_payload(
        self,
        payload: object,
        *,
        endpoint: str,
        label: str,
    ) -> pd.DataFrame:
        """Classify a component payload and record the correct fetch status.

        Delegates classification to ``classify_component_payload`` so
        operational callers share the same cjapy payload contract as the main
        SDR fetch path.
        """
        outcome = classify_component_payload(payload)
        if outcome.status == "success":
            self.logger.info("Successfully fetched %s %s", outcome.item_count, label)
            self._record_fetch_status(endpoint, "success", item_count=outcome.item_count)
            return outcome.frame

        if outcome.status == "empty":
            self.logger.warning("No %s returned from API", label)
            self._record_fetch_status(endpoint, "empty", reason=outcome.reason, item_count=0)
            return outcome.frame

        self.logger.error(
            "%s fetch returned %s payload (%s)",
            label.capitalize(),
            outcome.status,
            outcome.reason,
        )
        self._record_fetch_status(
            endpoint,
            "failed",
            reason=outcome.reason,
            error_message=outcome.error_message,
        )
        return outcome.frame

    def _fetch_metrics(self, data_view_id: str) -> pd.DataFrame:
        """Fetch metrics with error handling and retry"""
        try:
            self.logger.debug("Fetching metrics for %s", data_view_id)

            # Use retry for transient network errors with circuit breaker support
            metrics = self._timed_api_call(
                partial(fetch_component_payload, self.cja, "metrics", data_view_id, inclType=True, full=True),
                operation_name="getMetrics",
            )

            return self._normalize_component_payload(
                metrics,
                endpoint="metrics",
                label="metrics",
            )

        except CircuitBreakerOpen as e:
            self.logger.warning("Circuit breaker open for metrics fetch: %s", e.message)
            self._record_fetch_status(
                "metrics",
                "failed",
                reason="circuit_breaker_open",
                error_message=e.message,
            )
            return pd.DataFrame()
        # cja-rule: allow CJA017 the error is logged and the fetch is recorded as failed
        except AttributeError as e:
            self.logger.error("API method error - getMetrics may not be available: %s", error_text(e))
            self._record_fetch_status(
                "metrics",
                "failed",
                reason="attribute_error",
                error_message=error_text(e),
            )
            return pd.DataFrame()
        except Exception as e:  # noqa: BLE001 - preserve resilient fallback-to-empty contract for metrics fetch
            self.logger.error("Failed to fetch metrics: %s", error_text(e))
            self._record_fetch_status("metrics", "failed", reason="exception", error_message=error_text(e))
            return pd.DataFrame()

    def _fetch_dimensions(self, data_view_id: str) -> pd.DataFrame:
        """Fetch dimensions with error handling and retry"""
        try:
            self.logger.debug("Fetching dimensions for %s", data_view_id)

            # Use retry for transient network errors with circuit breaker support
            dimensions = self._timed_api_call(
                partial(fetch_component_payload, self.cja, "dimensions", data_view_id, inclType=True, full=True),
                operation_name="getDimensions",
            )

            return self._normalize_component_payload(
                dimensions,
                endpoint="dimensions",
                label="dimensions",
            )

        except CircuitBreakerOpen as e:
            self.logger.warning("Circuit breaker open for dimensions fetch: %s", e.message)
            self._record_fetch_status(
                "dimensions",
                "failed",
                reason="circuit_breaker_open",
                error_message=e.message,
            )
            return pd.DataFrame()
        # cja-rule: allow CJA017 the error is logged and the fetch is recorded as failed
        except AttributeError as e:
            self.logger.error("API method error - getDimensions may not be available: %s", error_text(e))
            self._record_fetch_status(
                "dimensions",
                "failed",
                reason="attribute_error",
                error_message=error_text(e),
            )
            return pd.DataFrame()
        except Exception as e:  # noqa: BLE001 - preserve resilient fallback-to-empty contract for dimensions fetch
            self.logger.error("Failed to fetch dimensions: %s", error_text(e))
            self._record_fetch_status("dimensions", "failed", reason="exception", error_message=error_text(e))
            return pd.DataFrame()

    def _fetch_dataview_info(self, data_view_id: str) -> DataViewPayload | dict[str, Any]:
        """Fetch data view information with error handling and retry"""
        try:
            self.logger.debug("Fetching data view information for %s", data_view_id)

            # Use retry for transient network errors with circuit breaker support
            lookup_data = self._timed_api_call(
                partial(self.cja.getDataView, data_view_id), operation_name="getDataView"
            )

            assessment = assess_dataview_lookup_payload(lookup_data, expected_data_view_id=data_view_id)
            if not assessment.is_valid:
                self.logger.error("Data view information returned invalid payload (%s)", assessment.reason)
                self._record_fetch_status(
                    "dataview",
                    "failed",
                    reason=assessment.reason,
                    error_message="invalid data view lookup payload",
                )
                detail = "invalid data view lookup payload"
                if isinstance(lookup_data, dict):
                    message = lookup_data.get("error") or lookup_data.get("message")
                    if message is not None:
                        detail = str(message)
                return self._build_lookup_failure_payload(
                    data_view_id,
                    reason=assessment.reason,
                    error_message=detail,
                )

            validated_payload = assessment.payload or {}
            self.logger.info("Successfully fetched data view info: %s", validated_payload.get("name") or "Unknown")
            self._record_fetch_status("dataview", "success")
            return validated_payload

        except CircuitBreakerOpen as e:
            self.logger.warning("Circuit breaker open for data view fetch: %s", e.message)
            self._record_fetch_status(
                "dataview",
                "failed",
                reason="circuit_breaker_open",
                error_message=e.message,
            )
            return self._build_lookup_failure_payload(
                data_view_id,
                reason="circuit_breaker_open",
                error_message=e.message,
                circuit_breaker_open=True,
            )
        except Exception as e:  # noqa: BLE001 - preserve resilient lookup-failure payload contract
            self.logger.error("Failed to fetch data view information: %s", error_text(e))
            self._record_fetch_status("dataview", "failed", reason="exception", error_message=error_text(e))
            return self._build_lookup_failure_payload(
                data_view_id,
                reason="exception",
                error_message=error_text(e),
            )

    @staticmethod
    def _build_lookup_failure_payload(
        data_view_id: str,
        *,
        reason: str,
        error_message: str | None = None,
        circuit_breaker_open: bool = False,
    ) -> dict[str, Any]:
        payload: dict[str, Any] = {
            "name": "Unknown",
            "id": data_view_id,
            "lookup_failed": True,
            "lookup_failure_reason": reason,
        }
        if error_message:
            payload["error"] = error_message
        if circuit_breaker_open:
            payload["circuit_breaker_open"] = True
        return payload

    def get_tuner_statistics(self) -> dict[str, Any] | None:
        """Get API tuner statistics if tuning is enabled."""
        if self.tuner is not None:
            return self.tuner.get_statistics()
        return None
