"""
Org-wide component analyzer.

This module provides the main analysis engine for org-wide component analysis.
"""

from __future__ import annotations

import logging
import math
import random
import re
import threading
import time
from array import array
from collections import defaultdict
from collections.abc import Iterator, Mapping
from concurrent.futures import FIRST_COMPLETED, ThreadPoolExecutor, wait
from dataclasses import replace
from datetime import UTC, datetime, timedelta
from typing import TYPE_CHECKING, Any

import pandas as pd
from tqdm import tqdm

from cja_auto_sdr.api.client import _normalize_dataview_listing_payload_or_raise
from cja_auto_sdr.api.dataview_listing import list_data_views
from cja_auto_sdr.api.fetch import ComponentFetchFailure, fetch_component_payload
from cja_auto_sdr.core.api_types import api_text
from cja_auto_sdr.core.constants import (
    DEFAULT_ORG_REPORT_WORKERS,
    GOVERNANCE_MAX_OVERLAP_THRESHOLD,
    effective_governance_overlap_threshold,
)
from cja_auto_sdr.core.discovery_payloads import (
    TOLERATED_LEGACY_LOOKUP_REASONS,
    PayloadKind,
    assess_dataview_lookup_payload,
)
from cja_auto_sdr.core.exceptions import LockOwnershipLostError
from cja_auto_sdr.core.logging import release_abandoned_log_locks
from cja_auto_sdr.core.text import cut_text
from cja_auto_sdr.inventory.utils import extract_owner
from cja_auto_sdr.org.models import (
    ComponentDistribution,
    ComponentInfo,
    DataViewCluster,
    DataViewSummary,
    OrgReportConfig,
    OrgReportLockRuntimeState,
    OrgReportResult,
    SimilarityPair,
)
from cja_auto_sdr.org.snapshot_utils import sorted_snapshot_strings

if TYPE_CHECKING:
    import cjapy

    from cja_auto_sdr.core.api_types import DataViewPayload
    from cja_auto_sdr.core.logging import AnyLogger

from cja_auto_sdr.core.exceptions import error_text
from cja_auto_sdr.org.cache import OrgReportCache, OrgReportLock

# The only component fields the org report reads besides the default ``id`` and
# ``name``: ``type`` and ``sourceFieldType`` drive the standard/derived counts.
ORG_REPORT_COMPONENT_EXPANSION = "type,sourceFieldType"

# Pre-compiled regex patterns for stale component detection.
# Shared by _audit_naming_conventions and _detect_stale_components so that
# both code paths use the same unified set of keywords.
# "/" is a left boundary because component IDs look like "metrics/test_orders".
_STALE_KEYWORDS_RE = re.compile(
    r"(^|[/_\-\s])(test|old|temp|tmp|backup|copy|deprecated|legacy|archive|obsolete|unused)([_\-\s]|$)",
    re.IGNORECASE,
)
_VERSION_SUFFIX_RE = re.compile(r"[_\-]v\d+$", re.IGNORECASE)
_DATE_PATTERN_RE = re.compile(r"[_\-]?(20\d{2}[01]\d[0-3]\d|20\d{2}[_\-][01]\d[_\-][0-3]\d)([_\-]|$)")


class _PairwiseJaccard(Mapping[tuple[int, int], float]):
    def __init__(self, component_sizes: list[int]):
        self.component_sizes = component_sizes
        self.intersections = array("Q")
        self.distances = array("d")

    def __len__(self) -> int:
        return len(self.intersections)

    def __iter__(self) -> Iterator[tuple[int, int]]:
        n = len(self.component_sizes)
        for i in range(n):
            for j in range(i + 1, n):
                yield i, j

    def __getitem__(self, key: tuple[int, int]) -> float:
        if not isinstance(key, tuple) or len(key) != 2:
            raise KeyError(key)
        i, j = key
        n = len(self.component_sizes)
        if not isinstance(i, int) or not isinstance(j, int) or not 0 <= i < j < n:
            raise KeyError(key)
        index = n * i - i * (i + 1) // 2 + j - i - 1
        shared = self.intersections[index]
        union = self.component_sizes[i] + self.component_sizes[j] - shared
        return shared / union if union > 0 else 0.0

    def iter_scores(self) -> Iterator[tuple[tuple[int, int], float, int, int]]:
        for (i, j), shared in zip(self, self.intersections, strict=True):
            union = self.component_sizes[i] + self.component_sizes[j] - shared
            yield (i, j), shared / union if union > 0 else 0.0, shared, union


def _with_listing_name(summary: DataViewSummary, listing_row: DataViewPayload) -> DataViewSummary:
    """Return ``summary`` with the current listing name; cached component data stays as is."""
    name = listing_row.get("name")
    if isinstance(name, str) and name and name != summary.data_view_name:
        return replace(summary, data_view_name=name)
    return summary


def _listing_modified(dv: DataViewPayload) -> str | None:
    """Return the modification time of a listing row, or None when it has none."""
    return api_text(dv.get("modified")) or api_text(dv.get("modifiedDate")) or None


class OrgComponentAnalyzer:
    """Analyze component distribution across all data views in an organization.

    This class provides comprehensive org-wide analysis including:
    - Component distribution (core/common/limited/isolated)
    - Pairwise similarity matrix using Jaccard similarity
    - Governance recommendations based on analysis results

    Args:
        cja: Initialized CJA API client
        config: OrgReportConfig with analysis parameters
        logger: Logger instance for output
        org_id: Organization ID
        cache: Optional OrgReportCache for incremental analysis
    """

    _lock_health_poll_seconds = 0.25
    _NON_LIVE_CONTENTION_LOCK_HOSTS = frozenset({"released"})
    _NON_LIVE_CONTENTION_LOCK_STARTED_AT_VALUES = frozenset({"1970-01-01T00:00:00+00:00"})

    def __init__(
        self,
        cja: cjapy.CJA,
        config: OrgReportConfig,
        logger: AnyLogger,
        org_id: str = "unknown",
        cache: OrgReportCache | None = None,
    ):
        self.cja = cja
        self.config = config
        self.logger = logger
        self.org_id = org_id
        self.cache = cache
        self._thread_local = threading.local()
        self._active_lock: OrgReportLock | None = None
        self.listing_error: Exception | None = None
        """Why the list of data views could not be read. None after a successful listing."""
        self._lock_runtime_state = OrgReportLockRuntimeState(
            stale_threshold_seconds=self.config.lock_stale_threshold_seconds
        )

    def _apply_clear_cache_option(self) -> None:
        """Clear the org cache if requested. Runs only once the org lock is held (or skipped)."""
        if self.config.clear_cache and self.cache:
            self.cache.invalidate()
            self.logger.info("Cache cleared")

    @property
    def last_lock_backend(self) -> str | None:
        return self._lock_runtime_state.backend

    @property
    def lock_runtime_state(self) -> OrgReportLockRuntimeState:
        """Return a snapshot of lock runtime state captured during execution."""
        return replace(self._lock_runtime_state)

    def _reset_lock_runtime_state(self) -> None:
        self._lock_runtime_state = OrgReportLockRuntimeState(
            stale_threshold_seconds=self.config.lock_stale_threshold_seconds
        )

    def _record_lock_runtime_state(
        self,
        *,
        acquired: bool,
        contention: bool,
        backend: str | None = None,
        ownership_lost: bool = False,
        holder_pid: int | None = None,
        holder_owner: str | None = None,
        started_at: str | None = None,
    ) -> None:
        self._lock_runtime_state = OrgReportLockRuntimeState(
            observed=True,
            acquired=acquired,
            contention=contention,
            stale_threshold_seconds=self.config.lock_stale_threshold_seconds,
            backend=backend,
            ownership_lost=ownership_lost,
            holder_pid=holder_pid,
            holder_owner=holder_owner,
            started_at=started_at,
        )

    def _mark_lock_ownership_lost(self) -> None:
        self._lock_runtime_state.observed = True
        self._lock_runtime_state.acquired = True
        self._lock_runtime_state.contention = False
        self._lock_runtime_state.ownership_lost = True

    @staticmethod
    def _normalize_lock_info_text(value: object) -> str | None:
        if value is None:
            return None
        text = str(value).strip()
        return text or None

    @classmethod
    def _normalize_lock_info_int(cls, value: object, _field_name: str = "") -> int | None:
        """Normalize a lock-info field to int or None.

        Rejects booleans, accepts ints directly, attempts int() parse on strings.
        ``_field_name`` is retained only for compatibility with older call sites.
        """
        if isinstance(value, bool):
            return None
        if isinstance(value, int):
            return value
        if isinstance(value, str):
            stripped = value.strip()
            if not stripped:
                return None
            try:
                return int(stripped)
            except ValueError:
                return None
        return None

    @classmethod
    def _normalize_lock_info_pid(cls, value: object) -> int | None:
        return cls._normalize_lock_info_int(value)

    @classmethod
    def _normalize_lock_info_version(cls, value: object) -> int | None:
        return cls._normalize_lock_info_int(value)

    @classmethod
    def _is_legacy_contention_lock_info(cls, lock_info: Mapping[str, Any]) -> bool:
        """Legacy lock metadata can synthesize host locally when read back."""
        version = cls._normalize_lock_info_version(lock_info.get("version"))
        if version is not None:
            return version <= 0
        backend = cls._normalize_lock_info_text(lock_info.get("backend"))
        return backend == "legacy"

    @classmethod
    def _is_non_live_contention_lock_info(
        cls,
        *,
        holder_pid: int | None,
        started_at: str | None,
        host_identity: str | None,
        owner_identity: str | None,
    ) -> bool:
        """Treat tombstones and similar sentinels as unknown holder metadata."""
        if host_identity in cls._NON_LIVE_CONTENTION_LOCK_HOSTS:
            return True
        if owner_identity is not None:
            return False
        if holder_pid is not None and holder_pid < 0:
            return True
        return started_at in cls._NON_LIVE_CONTENTION_LOCK_STARTED_AT_VALUES

    @classmethod
    def _select_contention_holder_identity(
        cls,
        lock_info: Mapping[str, Any],
        *,
        host_identity: str | None,
        owner_identity: str | None,
    ) -> str | None:
        """Prefer live-host identity only when the metadata format makes host authoritative."""
        if cls._is_legacy_contention_lock_info(lock_info):
            return owner_identity
        return host_identity or owner_identity

    @classmethod
    def _extract_contention_lock_info(cls, lock_info: object) -> tuple[int | None, str | None, str | None, str | None]:
        """Normalize holder metadata with legacy-aware host/owner precedence."""
        if not isinstance(lock_info, Mapping):
            return None, None, None, None

        holder_pid = cls._normalize_lock_info_pid(lock_info.get("pid"))
        started_at = cls._normalize_lock_info_text(lock_info.get("started_at"))
        host_identity = cls._normalize_lock_info_text(lock_info.get("host"))
        owner_identity = cls._normalize_lock_info_text(lock_info.get("owner"))
        if cls._is_non_live_contention_lock_info(
            holder_pid=holder_pid,
            started_at=started_at,
            host_identity=host_identity,
            owner_identity=owner_identity,
        ):
            holder_pid = None
            started_at = None
            host_identity = None
            owner_identity = None
        holder_identity = cls._select_contention_holder_identity(
            lock_info,
            host_identity=host_identity,
            owner_identity=owner_identity,
        )

        return (
            holder_pid,
            started_at,
            holder_identity,
            cls._normalize_lock_info_text(lock_info.get("backend")),
        )

    def run_analysis(self) -> OrgReportResult:
        """Execute the full org-wide component analysis.

        Returns:
            OrgReportResult containing all analysis data

        Raises:
            ConcurrentOrgReportError: If another org-report is already running for this org
        """
        self._reset_lock_runtime_state()

        # Check for concurrent runs (unless skip_lock is set)
        if not self.config.skip_lock:
            from cja_auto_sdr.core.exceptions import ConcurrentOrgReportError

            lock = OrgReportLock(
                self.org_id,
                stale_threshold_seconds=self.config.lock_stale_threshold_seconds,
            )

            # Try to acquire the lock before starting
            with lock:
                if not lock.acquired:
                    if isinstance(error := lock.acquire_error, OSError):
                        # For example a full disk. No other run is there, so the user must not wait for one.
                        self._record_lock_runtime_state(acquired=False, contention=False, backend=lock.backend_name)
                        raise OSError(
                            error.errno,
                            f"Cannot write the lock file ({error.strerror or error})",
                            str(lock.lock_file),
                        ) from error
                    lock_info = lock.get_lock_info()
                    holder_pid, started_at, holder_owner, lock_backend = self._extract_contention_lock_info(lock_info)
                    self._record_lock_runtime_state(
                        acquired=False,
                        contention=True,
                        backend=lock_backend,
                        holder_pid=holder_pid,
                        holder_owner=holder_owner,
                        started_at=started_at,
                    )
                    raise ConcurrentOrgReportError(
                        org_id=self.org_id,
                        lock_holder_pid=holder_pid,
                        started_at=started_at,
                        lock_holder_owner=holder_owner,
                        lock_backend=lock_backend,
                    )
                self._active_lock = lock
                self._record_lock_runtime_state(
                    acquired=True,
                    contention=False,
                    backend=lock.backend_name,
                )
                try:
                    self._assert_lock_healthy()
                    # Run the analysis while holding the lock
                    return self._run_analysis_impl()
                except LockOwnershipLostError:
                    self._mark_lock_ownership_lost()
                    raise
                finally:
                    self._active_lock = None
        else:
            # Skip lock (for testing)
            self._record_lock_runtime_state(acquired=False, contention=False)
            return self._run_analysis_impl()

    def _assert_lock_healthy(self) -> None:
        if self._active_lock is None:
            return
        self._active_lock.ensure_healthy()

    @staticmethod
    def _cancel_futures_best_effort(futures: dict[Any, Any]) -> None:
        for future in futures:
            try:
                future.cancel()
            except Exception as e:  # noqa: BLE001 - best-effort cancellation should not fail analysis shutdown.
                logging.getLogger(__name__).debug("Best-effort future cancel failed: %s", error_text(e))
                continue

    @staticmethod
    def _normalize_exception_message(error: Exception) -> str:
        """Return a stable, non-empty message for surfaced exceptions.

        This is the *write-time* normalization layer: it runs once when the
        exception is caught and the resulting string is stored in
        ``DataViewSummary.error``.  The *read-time* layer lives in
        ``DataViewSummary.normalized_error_reason`` and is the canonical
        accessor that all output writers should use.
        """
        normalized = " ".join(error_text(error).split())
        return normalized or type(error).__name__

    def _run_analysis_impl(self) -> OrgReportResult:
        """Internal implementation of org-wide analysis (called within lock)."""
        start_time = time.monotonic()
        timestamp = datetime.now(UTC).isoformat()
        self._assert_lock_healthy()
        self._apply_clear_cache_option()

        # 1. List and filter data views
        self.logger.info("Fetching data view list...")
        data_views, is_sampled, total_available = self._list_and_filter_data_views()
        self._assert_lock_healthy()

        if not data_views:
            if self.listing_error is None:
                self.logger.warning("No data views found matching criteria")
            checks, violations = self._evaluate_governance_thresholds(
                None,
                ComponentDistribution(),
                0,
                scope={
                    "selected_data_views": 0,
                    "successful_data_views": 0,
                    "failed_data_views": 0,
                    "total_available_data_views": total_available,
                    "is_sampled": is_sampled,
                },
                similarity_unavailable_reason="no_data_views",
            )
            return OrgReportResult(
                governance_checks=checks,
                governance_violations=violations if checks else None,
                timestamp=timestamp,
                org_id=self.org_id,
                parameters=self.config,
                data_view_summaries=[],
                component_index={},
                distribution=ComponentDistribution(),
                similarity_pairs=None,
                recommendations=[],
                duration=time.monotonic() - start_time,
                is_sampled=is_sampled,
                total_available_data_views=total_available,
            )

        if is_sampled:
            self.logger.info("Sampled %s from %s available data views", len(data_views), total_available)
        else:
            self.logger.info("Found %s data views to analyze", len(data_views))

        # 2. Fetch components for each data view in parallel
        self.logger.info("Fetching components from all data views...")
        summaries = self._fetch_all_data_views(data_views)
        self._assert_lock_healthy()

        # 3. Build component index
        self.logger.info("Building component index...")
        component_index = self._build_component_index(summaries)
        self._assert_lock_healthy()
        self.logger.info("Indexed %s unique components", len(component_index))

        # 3.5. Check memory warning
        self._check_memory_warning(component_index)

        # 4. Compute distribution
        self.logger.info("Computing distribution buckets...")
        successful_summaries = [summary for summary in summaries if not summary.has_error]
        distribution = self._compute_distribution(component_index, len(successful_summaries))
        self._assert_lock_healthy()

        # 5. Retain all pairwise distances only when clustering needs them.
        # Similarity alone streams scores and retains only qualifying pairs.
        similarity_pairs = None
        pairwise_data = None
        need_similarity = not self.config.skip_similarity and not self.config.org_stats_only
        need_clustering = self.config.enable_clustering and not self.config.org_stats_only
        similarity_guardrail_blocked = False

        if need_similarity:
            max_dvs = self.config.similarity_max_dvs
            if max_dvs is not None and len(successful_summaries) > max_dvs and not self.config.force_similarity:
                self.logger.warning(
                    "Skipping similarity matrix: %s data views exceed guardrail of %s. "
                    "Use --force-similarity or increase --similarity-max-dvs to override.",
                    len(successful_summaries),
                    max_dvs,
                )
                similarity_guardrail_blocked = True

        if need_clustering:
            self.logger.info("Computing pairwise Jaccard distances...")
            pairwise_data = self._compute_pairwise_jaccard(summaries)
            self._assert_lock_healthy()

        if need_similarity and not similarity_guardrail_blocked:
            self.logger.info("Computing similarity matrix...")
            similarity_pairs = self._compute_similarity_matrix(summaries, precomputed=pairwise_data)
            if not need_clustering:
                self._assert_lock_healthy()
            effective_threshold = effective_governance_overlap_threshold(self.config.overlap_threshold)
            self.logger.info("Found %s pairs above threshold (>= %s)", len(similarity_pairs), effective_threshold)
        elif self.config.org_stats_only:
            self.logger.info("Skipping similarity matrix (--org-stats mode)")
        elif self.config.skip_similarity:
            self.logger.info("Skipping similarity matrix (--skip-similarity)")

        # 6. Compute clusters (if enabled and not org-stats mode)
        clusters = None
        if need_clustering:
            self.logger.info("Computing data view clusters...")
            clusters = self._compute_clusters(summaries, precomputed=pairwise_data)
            if clusters:
                self.logger.info("Found %s clusters", len(clusters))

        # 7. Generate recommendations
        self.logger.info("Generating recommendations...")
        recommendations = self._generate_recommendations(summaries, component_index, distribution, similarity_pairs)
        self._assert_lock_healthy()

        similarity_unavailable_reason = None
        if self.config.org_stats_only:
            similarity_unavailable_reason = "org_stats_only"
        elif self.config.skip_similarity:
            similarity_unavailable_reason = "skip_similarity"
        elif similarity_guardrail_blocked:
            similarity_unavailable_reason = "similarity_guardrail"
        governance_checks, violations = self._evaluate_governance_thresholds(
            similarity_pairs,
            distribution,
            len(component_index),
            scope={
                "selected_data_views": len(summaries),
                "successful_data_views": len(successful_summaries),
                "failed_data_views": len(summaries) - len(successful_summaries),
                "total_available_data_views": total_available,
                "is_sampled": is_sampled,
            },
            similarity_unavailable_reason=similarity_unavailable_reason,
        )
        governance_violations = violations if governance_checks else None
        thresholds_exceeded = bool(violations)
        if governance_checks:
            self.logger.info("Checking governance thresholds...")
        if thresholds_exceeded:
            self.logger.warning("Governance thresholds exceeded: %s violation(s)", len(violations))
        self._assert_lock_healthy()

        # 9. Naming audit (Feature 3)
        naming_audit = None
        if self.config.audit_naming or self.config.flag_stale:
            self.logger.info("Auditing naming conventions...")
            naming_audit = self._audit_naming_conventions(component_index)
        self._assert_lock_healthy()

        # 10. Owner summary (Feature 5)
        owner_summary = None
        if self.config.include_owner_summary:
            if self.config.include_metadata:
                self.logger.info("Computing owner summary...")
                owner_summary = self._compute_owner_summary(summaries)
            else:
                self.logger.warning("--owner-summary requires --include-metadata")

        # 11. Stale components (Feature 6)
        stale_components = None
        if self.config.flag_stale:
            self.logger.info("Detecting stale components...")
            stale_components = self._detect_stale_components(component_index)
            if stale_components:
                self.logger.info("Found %s components with stale naming patterns", len(stale_components))
        self._assert_lock_healthy()

        duration = time.monotonic() - start_time
        self.logger.info("Analysis complete in %.2fs", duration)

        return OrgReportResult(
            timestamp=timestamp,
            org_id=self.org_id,
            parameters=self.config,
            data_view_summaries=summaries,
            component_index=component_index,
            distribution=distribution,
            similarity_pairs=similarity_pairs,
            recommendations=recommendations,
            duration=duration,
            clusters=clusters,
            is_sampled=is_sampled,
            total_available_data_views=total_available,
            governance_checks=governance_checks,
            governance_violations=governance_violations,
            thresholds_exceeded=thresholds_exceeded,
            naming_audit=naming_audit,
            owner_summary=owner_summary,
            stale_components=stale_components,
        )

    def _validate_regex_pattern(self, pattern: str, name: str) -> re.Pattern[str] | None:
        """Validate and compile a regex pattern with basic ReDoS protection.

        Args:
            pattern: User-provided regex pattern
            name: Name for error messages (e.g., "filter", "exclude")

        Returns:
            Compiled pattern or None if invalid/too complex
        """
        # Basic complexity check - reject patterns with nested quantifiers
        # which are common sources of catastrophic backtracking
        dangerous_patterns = [
            r"\(\?[^)]*\+[^)]*\+",  # Nested + quantifiers
            r"\(\?[^)]*\*[^)]*\*",  # Nested * quantifiers
            r"(\.\*){3,}",  # Multiple .* in sequence
            r"(\.\+){3,}",  # Multiple .+ in sequence
        ]
        for dp in dangerous_patterns:
            if re.search(dp, pattern):
                self.logger.warning(
                    f"Potentially dangerous {name} pattern rejected (may cause slow matching): {pattern}",
                )
                return None

        try:
            return re.compile(pattern, re.IGNORECASE)
        except re.error as e:
            self.logger.warning("Invalid %s pattern: %s", name, e)
            return None

    @staticmethod
    def _data_view_name(dv: DataViewPayload, default: str = "") -> str:
        """Return the data view name, or ``default`` when it is missing, null, or NaN."""
        name = dv.get("name")
        return name if isinstance(name, str) else default

    def _list_and_filter_data_views(self) -> tuple[list[DataViewPayload], bool, int]:
        """List all data views and apply filter/exclude/sample patterns.

        Returns:
            Tuple of (data_view_list, is_sampled, total_available_count)
        """
        if self.config.sample_size is not None and self.config.sample_size < 1:
            raise ValueError("--sample must be at least 1")

        try:
            listing = list_data_views(self.cja, self.logger)
        except Exception as e:  # API boundary. The caller reads listing_error.
            self.logger.debug("Failed to list data views: %s", error_text(e), exc_info=True)
            self.listing_error = e
            return [], False, 0

        if listing is None:
            return [], False, 0

        all_data_views = _normalize_dataview_listing_payload_or_raise(
            listing,
            operation="getDataViews (org-report)",
        )
        if not all_data_views:
            return [], False, 0

        filtered = all_data_views

        # Apply include filter
        if self.config.filter_pattern:
            pattern = self._validate_regex_pattern(self.config.filter_pattern, "filter")
            if pattern:
                filtered = [dv for dv in filtered if pattern.search(self._data_view_name(dv))]
                self.logger.info("Filter '%s' matched %s data views", self.config.filter_pattern, len(filtered))

        # Apply exclude filter
        if self.config.exclude_pattern:
            pattern = self._validate_regex_pattern(self.config.exclude_pattern, "exclude")
            if pattern:
                before = len(filtered)
                filtered = [dv for dv in filtered if not pattern.search(self._data_view_name(dv))]
                self.logger.info(
                    "Exclude '%s' removed %s data views", self.config.exclude_pattern, before - len(filtered)
                )

        # Track total available before sampling/limiting
        total_available = len(filtered)
        is_sampled = False

        # Apply sampling (before limit)
        if self.config.sample_size and len(filtered) > self.config.sample_size:
            if self.config.sample_stratified:
                filtered = self._stratified_sample(filtered, self.config.sample_size)
            else:
                random.seed(self.config.sample_seed)
                filtered = random.sample(filtered, self.config.sample_size)
            is_sampled = True
            self.logger.info("Sampled %s data views (seed=%s)", len(filtered), self.config.sample_seed)

        # Apply limit (after sampling)
        if self.config.limit and len(filtered) > self.config.limit:
            self.logger.info("Limiting to first %s data views", self.config.limit)
            filtered = filtered[: self.config.limit]

        return filtered, is_sampled, total_available

    def _stratified_sample(self, data_views: list[DataViewPayload], sample_size: int) -> list[DataViewPayload]:
        """Stratified sampling by data view name prefix.

        Groups data views by common prefix and samples proportionally from each group.

        Args:
            data_views: List of data view dicts
            sample_size: Target sample size

        Returns:
            Stratified sample of data views
        """
        random.seed(self.config.sample_seed)

        # Group by prefix (first word or chars before common separators)
        groups: dict[str, list[DataViewPayload]] = defaultdict(list)
        for dv in data_views:
            name = self._data_view_name(dv)
            # Extract prefix: first word or chars before - _ or space
            prefix = name.split()[0] if name.split() else name[:10]
            for sep in ["-", "_", " "]:
                if sep in prefix:
                    prefix = prefix.split(sep)[0]
                    break
            groups[prefix.lower()].append(dv)

        # Sample proportionally from each group
        sampled = []
        total = len(data_views)
        for group in groups.values():
            # Proportional allocation
            group_sample_size = max(1, int(sample_size * len(group) / total))
            if len(group) <= group_sample_size:
                sampled.extend(group)
            else:
                sampled.extend(random.sample(group, group_sample_size))

        # Adjust if we have too many or too few
        if len(sampled) > sample_size:
            sampled = random.sample(sampled, sample_size)
        elif len(sampled) < sample_size and len(sampled) < len(data_views):
            # Add more randomly from remaining
            remaining = [dv for dv in data_views if dv not in sampled]
            needed = min(sample_size - len(sampled), len(remaining))
            sampled.extend(random.sample(remaining, needed))

        return sampled

    def _fetch_all_data_views(self, data_views: list[DataViewPayload]) -> list[DataViewSummary]:
        """Fetch components for all data views in parallel.

        Uses cache when enabled to avoid redundant API calls.

        Args:
            data_views: List of data view dicts to fetch

        Returns:
            List of DataViewSummary objects
        """
        summaries = []
        to_fetch: list[DataViewPayload] = []
        cache_hits = 0
        cache_stale = 0

        # Check cache first if enabled
        if self.config.use_cache and self.cache:
            # Use smart validation if enabled
            if self.config.validate_cache:
                self.logger.info("Validating cached entries against modification timestamps...")
                to_fetch, valid_summaries, valid_count, stale_count = self._validate_cache_entries(data_views)
                summaries.extend(valid_summaries)
                cache_hits = valid_count
                cache_stale = stale_count
                if cache_hits > 0 or cache_stale > 0:
                    self.logger.info(
                        f"Cache validation: {cache_hits} valid, {cache_stale} stale, {len(to_fetch)} to fetch",
                    )
            else:
                # Standard age-based cache lookup
                required_flags = {
                    "include_names": self.config.include_names,
                    "include_metadata": self.config.include_metadata,
                    "include_component_types": self.config.include_component_types,
                }
                for dv in data_views:
                    dv_id = api_text(dv.get("id"))
                    cached = self.cache.get(dv_id, self.config.cache_max_age_hours, required_flags=required_flags)
                    if cached:
                        summaries.append(_with_listing_name(cached, dv))
                        cache_hits += 1
                    else:
                        to_fetch.append(dv)

                if cache_hits > 0:
                    self.logger.info("Cache: %s hits, %s to fetch", cache_hits, len(to_fetch))
        else:
            to_fetch = data_views

        if not to_fetch:
            return self._order_summaries_by_listing(summaries, data_views)

        pending_cache: list[DataViewSummary] = []
        # Bind validation evidence to the listing that scheduled these fetches,
        # independently of optional metadata enrichment from getDataView().
        validation_modified_by_id = {api_text(dv.get("id")): _listing_modified(dv) for dv in to_fetch}

        # Use explicit executor lifecycle so lock-loss can fail closed immediately.
        executor = ThreadPoolExecutor(max_workers=min(DEFAULT_ORG_REPORT_WORKERS, len(to_fetch)))
        futures: dict[Any, DataViewPayload] = {}
        lock_lost = False
        interrupted = False
        try:
            futures = {executor.submit(self._fetch_data_view_components, dv): dv for dv in to_fetch}

            desc = "Fetching data views" if not cache_hits else f"Fetching {len(to_fetch)} uncached"
            with tqdm(
                total=len(to_fetch),
                desc=desc,
                unit="dv",
                bar_format="{l_bar}{bar}| {n_fmt}/{total_fmt} [{elapsed}<{remaining}]",
                leave=True,
                disable=self.config.quiet or None,  # None: no bar when the stream is not a terminal
            ) as pbar:
                remaining = set(futures)
                while remaining:
                    self._assert_lock_healthy()
                    done, remaining = wait(
                        remaining,
                        timeout=self._lock_health_poll_seconds,
                        return_when=FIRST_COMPLETED,
                    )
                    if not done:
                        # Poll lock health while all futures are still running.
                        self._assert_lock_healthy()
                        continue

                    for future in done:
                        dv = futures[future]
                        try:
                            summary = future.result()
                            summaries.append(summary)

                            # Store in cache if enabled (batch to reduce disk writes)
                            # A failed metadata lookup is not cached, so the next run tries it again.
                            if (
                                self.config.use_cache
                                and self.cache
                                and not summary.has_error
                                and not summary.metadata_lookup_failed
                            ):
                                pending_cache.append(summary)

                            if summary.has_error:
                                pbar.set_postfix_str(
                                    f"✗ {cut_text(self._data_view_name(dv) or str(dv.get('id', '?')), 20)}"
                                )
                            else:
                                pbar.set_postfix_str(f"✓ {summary.metric_count}m/{summary.dimension_count}d")
                        except LockOwnershipLostError:
                            raise
                        except (
                            Exception  # noqa: BLE001 - per-data-view failures are isolated into summary error rows.
                        ) as e:
                            error_msg = self._normalize_exception_message(e)
                            summaries.append(
                                DataViewSummary(
                                    data_view_id=api_text(dv.get("id"), "unknown"),
                                    data_view_name=self._data_view_name(dv, "Unknown"),
                                    error=error_msg,
                                ),
                            )
                        pbar.update(1)
                        self._assert_lock_healthy()
        except BaseException as exc:  # Intentional: any exit (incl. KeyboardInterrupt) must cancel queued fetches.
            interrupted = True
            lock_lost = isinstance(exc, LockOwnershipLostError)
            release_abandoned_log_locks()
            self._cancel_futures_best_effort(futures)
            raise
        finally:
            if interrupted and not lock_lost:
                # Keep the org lock (held by our caller) until running fetches finish;
                # releasing it early lets a second run overlap with live API threads.
                in_flight = sum(1 for f in futures if not f.done())
                if in_flight:
                    self.logger.warning(
                        "Waiting for %d in-flight data view fetch(es) to finish before releasing the lock...",
                        in_flight,
                    )
            # Lock loss fails closed (no wait); otherwise always join in-flight work.
            executor.shutdown(wait=not lock_lost, cancel_futures=interrupted)

        if self.config.use_cache and self.cache and pending_cache:
            self.cache.put_many(
                pending_cache,
                include_names=self.config.include_names,
                include_metadata=self.config.include_metadata,
                include_component_types=self.config.include_component_types,
                validation_modified_by_id=validation_modified_by_id,
            )

        return self._order_summaries_by_listing(summaries, data_views)

    @staticmethod
    def _order_summaries_by_listing(
        summaries: list[DataViewSummary],
        data_views: list[DataViewPayload],
    ) -> list[DataViewSummary]:
        """Order summaries by data view listing position (unlisted IDs last, by ID).

        Fetches complete in thread-completion order and cache hits come first;
        downstream "first encountered wins" logic needs a stable order.
        """
        position: dict[str, int] = {}
        for index, dv in enumerate(data_views):
            position.setdefault(api_text(dv.get("id")), index)
        unlisted = len(position)
        return sorted(
            summaries,
            key=lambda s: (
                position.get(s.data_view_id, unlisted),
                str(s.data_view_id) if s.data_view_id not in position else "",
            ),
        )

    def _get_thread_client(self) -> cjapy.CJA:
        if not self.config.cja_per_thread:
            return self.cja

        client = getattr(self._thread_local, "cja", None)
        if client is None:
            import cjapy

            client = cjapy.CJA()
            self._thread_local.cja = client
        return client

    @staticmethod
    def _listing_metadata(
        dv: Mapping[str, Any],
    ) -> tuple[str | None, str | None, Any, Any, str | None] | None:
        """Return ``(owner, owner_id, created, modified, description)`` from a listing row.

        ``getDataViews()`` returns the same owner/created/modified/description
        fields as ``getDataView()``. Returns ``None`` when the row has no owner
        (a listing without metadata, which may still carry ``modified`` for cache
        validation), so callers fall back to the per-data-view lookup.
        """

        def _present(value: object) -> object:
            # DataFrame-sourced rows use NaN for missing values.
            if value is None or (isinstance(value, float) and math.isnan(value)):
                return None
            return value

        if not isinstance(_present(dv.get("owner")), Mapping):
            return None
        owner, owner_id = extract_owner(_present(dv.get("owner")))
        created = _present(dv.get("created")) or _present(dv.get("createdDate"))
        modified = _present(dv.get("modified")) or _present(dv.get("modifiedDate"))
        raw_description = _present(dv.get("description"))
        description = raw_description if isinstance(raw_description, str) else None
        return owner, owner_id, created, modified, description

    def _fetch_component_summary(
        self, cja: cjapy.CJA, component: str, dv_id: str
    ) -> tuple[set[str], dict[str, str] | None, int, int]:
        """Fetch one component kind ("metrics" or "dimensions") for a data view.

        Returns (ids, names, standard_count, derived_count). ``names`` stays None
        unless names were requested, and the counts stay 0 unless component types
        were requested.
        """
        df = fetch_component_payload(
            cja,
            component,
            dv_id,
            inclType=True,
            full=True,
            expansion=ORG_REPORT_COMPONENT_EXPANSION,
        )
        if isinstance(df, ComponentFetchFailure):
            raise RuntimeError(df.message)
        ids: set[str] = set()
        names = None
        standard_count = 0
        derived_count = 0
        if df is not None and not df.empty:
            if "id" in df.columns:
                ids = set(df["id"].dropna().astype(str).tolist())
            # Capture names if requested (vectorized)
            if self.config.include_names and "name" in df.columns:
                valid = df.dropna(subset=["id", "name"])
                names = dict(zip(valid["id"].astype(str), valid["name"].astype(str), strict=False))
            # Count standard vs derived components (vectorized)
            if self.config.include_component_types:
                type_col = (
                    df.get("type", pd.Series("", index=df.index, dtype=object)).fillna("").astype(str).str.lower()
                )
                source_col = (
                    df.get("sourceFieldType", pd.Series("", index=df.index, dtype=object))
                    .fillna("")
                    .astype(str)
                    .str.lower()
                )
                is_derived = type_col.str.contains("derived", na=False) | source_col.str.contains("derived", na=False)
                derived_count = int(is_derived.sum())
                standard_count = len(df) - derived_count
        return ids, names, standard_count, derived_count

    def _fetch_data_view_components(self, dv: DataViewPayload) -> DataViewSummary:
        """Fetch metrics and dimensions for a single data view.

        Args:
            dv: Data view dict with 'id' and 'name' keys

        Returns:
            DataViewSummary with component IDs (and names if include_names=True)
        """
        dv_id = api_text(dv.get("id"))
        dv_name = self._data_view_name(dv, "Unknown")
        start_time = time.monotonic()

        try:
            cja = self._get_thread_client()
            metric_ids, metric_names, standard_metric_count, derived_metric_count = self._fetch_component_summary(
                cja, "metrics", dv_id
            )
            (
                dimension_ids,
                dimension_names,
                standard_dimension_count,
                derived_dimension_count,
            ) = self._fetch_component_summary(cja, "dimensions", dv_id)

            # Fetch metadata if enabled
            owner = None
            owner_id = None
            created = None
            modified = None
            description = None
            has_description = False
            metadata_lookup_failed = False

            listing_metadata = self._listing_metadata(dv) if self.config.include_metadata else None
            if listing_metadata is not None:
                # getDataViews() already returned the metadata; skip a getDataView() per data view.
                owner, owner_id, created, modified, description = listing_metadata
                has_description = bool(description and description.strip())
            elif self.config.include_metadata:
                metadata_lookup_failed = True
                try:
                    # cja-rule: allow CJA001 the details are optional, and the code below reads the error answer
                    raw_dv_details = cja.getDataView(dv_id)
                except Exception as e:  # noqa: BLE001 - metadata enrichment is optional and best-effort only.
                    self.logger.warning("Metadata fetch raised for %s: %s", dv_id, error_text(e))
                    raw_dv_details = None

                if raw_dv_details is not None:
                    metadata_assessment = assess_dataview_lookup_payload(raw_dv_details, expected_data_view_id=dv_id)
                    tolerated_legacy_metadata = (
                        isinstance(raw_dv_details, dict)
                        and metadata_assessment.kind is PayloadKind.ERROR
                        and metadata_assessment.reason in TOLERATED_LEGACY_LOOKUP_REASONS
                    )
                    dv_details = metadata_assessment.payload or raw_dv_details
                    if isinstance(dv_details, dict) and (metadata_assessment.is_valid or tolerated_legacy_metadata):
                        metadata_lookup_failed = False
                        owner, owner_id = extract_owner(dv_details.get("owner"))
                        created = dv_details.get("created") or dv_details.get("createdDate")
                        modified = dv_details.get("modified") or dv_details.get("modifiedDate")
                        raw_description = dv_details.get("description")
                        description = None if raw_description is None else str(raw_description)
                        has_description = bool(description and description.strip())
                    else:
                        self.logger.warning(
                            "Metadata fetch returned %s payload for %s (%s)",
                            metadata_assessment.kind.value,
                            dv_id,
                            metadata_assessment.reason,
                        )

            return DataViewSummary(
                data_view_id=dv_id,
                data_view_name=dv_name,
                metric_ids=metric_ids,
                dimension_ids=dimension_ids,
                metric_count=len(metric_ids),
                dimension_count=len(dimension_ids),
                status=api_text(dv.get("status"), "active"),
                fetch_duration=time.monotonic() - start_time,
                metric_names=metric_names,
                dimension_names=dimension_names,
                standard_metric_count=standard_metric_count,
                derived_metric_count=derived_metric_count,
                standard_dimension_count=standard_dimension_count,
                derived_dimension_count=derived_dimension_count,
                owner=owner,
                owner_id=owner_id,
                created=created,
                modified=modified,
                description=description,
                has_description=has_description,
                metadata_lookup_failed=metadata_lookup_failed,
            )

        except Exception as e:  # noqa: BLE001 - preserve per-data-view resilience by returning an error summary.
            error_msg = self._normalize_exception_message(e)
            return DataViewSummary(
                data_view_id=dv_id,
                data_view_name=dv_name,
                error=error_msg,
                fetch_duration=time.monotonic() - start_time,
            )

    def _build_component_index(self, summaries: list[DataViewSummary]) -> dict[str, ComponentInfo]:
        """Build index mapping component_id -> ComponentInfo.

        Args:
            summaries: List of DataViewSummary objects

        Returns:
            Dict mapping component ID to ComponentInfo (with names if include_names=True)
        """
        index: dict[str, ComponentInfo] = {}
        # A cached summary can hold names from an earlier run with --include-names.
        include_names = self.config.include_names

        for summary in summaries:
            if summary.has_error:
                continue

            # Index metrics
            for metric_id in sorted(summary.metric_ids):
                if metric_id not in index:
                    # Get name from summary if available (first encountered wins)
                    metric_name = None
                    if include_names and summary.metric_names:
                        metric_name = summary.metric_names.get(metric_id)
                    index[metric_id] = ComponentInfo(
                        component_id=metric_id,
                        component_type="metric",
                        name=metric_name,
                        data_views=set(),
                    )
                index[metric_id].data_views.add(summary.data_view_id)

            # Index dimensions
            for dim_id in sorted(summary.dimension_ids):
                if dim_id not in index:
                    # Get name from summary if available (first encountered wins)
                    dim_name = None
                    if include_names and summary.dimension_names:
                        dim_name = summary.dimension_names.get(dim_id)
                    index[dim_id] = ComponentInfo(
                        component_id=dim_id,
                        component_type="dimension",
                        name=dim_name,
                        data_views=set(),
                    )
                index[dim_id].data_views.add(summary.data_view_id)

        return index

    def _estimate_component_index_memory(self, index: dict[str, ComponentInfo]) -> float:
        """Estimate memory usage of the component index in MB.

        Uses a heuristic formula:
        per_component = 200 (base object overhead)
                      + len(comp_id)
                      + len(name) if name else 0
                      + 50 * len(data_views) (set entries)
                      + 50 (misc overhead)

        Args:
            index: Component index to estimate

        Returns:
            Estimated memory usage in megabytes
        """
        total_bytes = 0
        for comp_id, info in index.items():
            base_overhead = 200
            id_size = len(comp_id)
            name_size = len(info.name) if info.name else 0
            data_views_size = 50 * len(info.data_views)
            misc_overhead = 50
            total_bytes += base_overhead + id_size + name_size + data_views_size + misc_overhead

        return total_bytes / (1024 * 1024)

    def _check_memory_warning(self, index: dict[str, ComponentInfo]) -> None:
        """Check if component index memory exceeds threshold and log warning or abort.

        Args:
            index: Component index to check

        Raises:
            MemoryLimitExceeded: If memory exceeds the hard limit (memory_limit_mb)
        """
        estimated_mb = self._estimate_component_index_memory(index)

        # Check hard limit first
        limit = self.config.memory_limit_mb
        if limit is not None and limit > 0 and estimated_mb > limit:
            from cja_auto_sdr.core.exceptions import MemoryLimitExceeded

            raise MemoryLimitExceeded(estimated_mb, limit)

        # Then check warning threshold
        threshold = self.config.memory_warning_threshold_mb
        if threshold is None or threshold <= 0:
            return  # Warning disabled

        if estimated_mb > threshold:
            self.logger.warning(
                "High memory usage detected: component index estimated at %.1fMB (threshold: %dMB). "
                "Consider using --limit, --sample, or --skip-similarity to reduce memory footprint.",
                estimated_mb,
                threshold,
            )

    def _compute_distribution(self, index: dict[str, ComponentInfo], total_dvs: int) -> ComponentDistribution:
        """Classify components into distribution buckets.

        Buckets:
        - Core: In >= core_threshold% of data views (or core_min_count)
        - Common: In 25-49% of data views
        - Limited: In 2+ data views but < 25%
        - Isolated: In exactly 1 data view

        Args:
            index: Component index
            total_dvs: Total number of data views analyzed

        Returns:
            ComponentDistribution with bucket assignments
        """
        if total_dvs == 0:
            return ComponentDistribution()

        # Determine core threshold using math.ceil for proper "X% or more" semantics
        # e.g., with 3 DVs and 50% threshold: ceil(3 * 0.5) = ceil(1.5) = 2 (correct)
        if self.config.core_min_count is not None:
            core_threshold_count = max(1, self.config.core_min_count)
        else:
            core_threshold_count = max(1, math.ceil(round(total_dvs * self.config.core_threshold, 9)))

        # Common threshold: 25% of DVs, but at least 2 to avoid overlap with isolated
        common_threshold_count = max(2, math.ceil(total_dvs / 4))

        distribution = ComponentDistribution()

        for comp_id, info in index.items():
            presence = info.presence_count

            # Check core threshold first to handle --core-min-count 1 correctly
            # (otherwise presence==1 would always go to isolated before being considered for core)
            if presence >= core_threshold_count:
                # Core
                if info.component_type == "metric":
                    distribution.core_metrics.append(comp_id)
                else:
                    distribution.core_dimensions.append(comp_id)
            elif presence >= common_threshold_count:
                # Common
                if info.component_type == "metric":
                    distribution.common_metrics.append(comp_id)
                else:
                    distribution.common_dimensions.append(comp_id)
            elif presence == 1:
                # Isolated (exactly 1 DV)
                if info.component_type == "metric":
                    distribution.isolated_metrics.append(comp_id)
                else:
                    distribution.isolated_dimensions.append(comp_id)
            else:
                # Limited (in 2+ data views but below common threshold)
                if info.component_type == "metric":
                    distribution.limited_metrics.append(comp_id)
                else:
                    distribution.limited_dimensions.append(comp_id)

        return distribution

    def _compute_pairwise_jaccard(self, summaries: list[DataViewSummary]) -> tuple[Any, ...]:
        """Compute all pairwise Jaccard similarities between valid data views.

        Returns the valid summaries list and a compact mapping of (i, j) index pairs
        to Jaccard similarity values. Shared by both similarity matrix and
        clustering to avoid duplicate O(n²) computation.

        Returns:
            Tuple of (valid_summaries, pairwise_similarities mapping)
        """
        valid, component_sets = self._prepare_jaccard_inputs(summaries)
        pairwise = _PairwiseJaccard([len(components) for components in component_sets])
        for _, score, shared, _ in self._iter_pairwise_jaccard(component_sets):
            pairwise.intersections.append(shared)
            pairwise.distances.append(1 - score)
        return valid, pairwise

    @staticmethod
    def _prepare_jaccard_inputs(summaries: list[DataViewSummary]) -> tuple[list[DataViewSummary], list[set[str]]]:
        """Keep nonempty successful views in input order and evaluate each set once."""
        valid = []
        component_sets = []
        for summary in summaries:
            if summary.error is not None:
                continue
            component_ids = summary.all_component_ids
            if component_ids:
                valid.append(summary)
                component_sets.append(component_ids)
        return valid, component_sets

    @staticmethod
    def _iter_pairwise_jaccard(
        component_sets: list[set[str]],
    ) -> Iterator[tuple[tuple[int, int], float, int, int]]:
        """Yield exact scores in input pair order without retaining rejected distances.

        Each component gets one bit position, and each view becomes one integer.
        The number of shared components is then the bit count of ``a & b``.
        """
        positions: dict[str, int] = {}
        masks: list[int] = []
        for component_ids in component_sets:
            bits = bytearray((len(positions) + len(component_ids)) // 8 + 1)
            for component_id in component_ids:
                position = positions.setdefault(component_id, len(positions))
                bits[position >> 3] |= 1 << (position & 7)
            masks.append(int.from_bytes(bits, "little"))
        sizes = [len(component_ids) for component_ids in component_sets]

        for i in range(len(masks)):
            mask_i = masks[i]
            size_i = sizes[i]
            for j in range(i + 1, len(masks)):
                intersection = (mask_i & masks[j]).bit_count()
                union = size_i + sizes[j] - intersection
                yield (i, j), intersection / union if union > 0 else 0.0, intersection, union

    def _compute_similarity_matrix(
        self,
        summaries: list[DataViewSummary],
        precomputed: tuple[Any, ...] | None = None,
    ) -> list[SimilarityPair]:
        """Compute pairwise Jaccard similarity between data views.

        Jaccard similarity = |A ∩ B| / |A U B|

        When include_drift is enabled, also captures which components are unique to each DV.
        Always includes pairs with >=90% similarity to support governance checks,
        even if the overlap threshold is higher.

        Args:
            summaries: List of DataViewSummary objects
            precomputed: Optional (valid_summaries, pairwise_similarities) from
                _compute_pairwise_jaccard to avoid redundant O(n²) computation.

        Returns:
            List of SimilarityPair objects above threshold, sorted by similarity
        """
        if precomputed is not None:
            valid_summaries, pairwise = precomputed
            component_sets = [s.all_component_ids for s in valid_summaries]
            scores = (
                pairwise.iter_scores()
                if isinstance(pairwise, _PairwiseJaccard)
                else ((pair, score, None, None) for pair, score in pairwise.items())
            )
        else:
            valid_summaries, component_sets = self._prepare_jaccard_inputs(summaries)
            scores = self._iter_pairwise_jaccard(component_sets)

        pairs = []
        min_similarity_threshold = effective_governance_overlap_threshold(self.config.overlap_threshold)

        for (i, j), similarity, shared_count, union_count in scores:
            if similarity >= min_similarity_threshold:
                dv1 = valid_summaries[i]
                dv2 = valid_summaries[j]
                set1 = component_sets[i]
                set2 = component_sets[j]

                intersection = shared_count if shared_count is not None else len(set1 & set2)
                union = union_count if union_count is not None else len(set1) + len(set2) - intersection

                # Compute drift details if enabled
                only_in_dv1 = []
                only_in_dv2 = []
                only_in_dv1_names = None
                only_in_dv2_names = None

                if self.config.include_drift:
                    only_in_dv1 = sorted(set1 - set2)
                    only_in_dv2 = sorted(set2 - set1)

                    if self.config.include_names:
                        only_in_dv1_names = {}
                        for comp_id in only_in_dv1:
                            name = dv1.get_component_name(comp_id)
                            if name:
                                only_in_dv1_names[comp_id] = name

                        only_in_dv2_names = {}
                        for comp_id in only_in_dv2:
                            name = dv2.get_component_name(comp_id)
                            if name:
                                only_in_dv2_names[comp_id] = name

                pairs.append(
                    SimilarityPair(
                        dv1_id=dv1.data_view_id,
                        dv1_name=dv1.data_view_name,
                        dv2_id=dv2.data_view_id,
                        dv2_name=dv2.data_view_name,
                        jaccard_similarity=round(similarity, 4),
                        shared_count=intersection,
                        union_count=union,
                        only_in_dv1=only_in_dv1,
                        only_in_dv2=only_in_dv2,
                        only_in_dv1_names=only_in_dv1_names,
                        only_in_dv2_names=only_in_dv2_names,
                    ),
                )

        return sorted(pairs, key=lambda p: p.jaccard_similarity, reverse=True)

    def _compute_clusters(
        self,
        summaries: list[DataViewSummary],
        precomputed: tuple[Any, ...] | None = None,
    ) -> list[DataViewCluster] | None:
        """Compute hierarchical clusters of related data views.

        Uses scipy for hierarchical clustering based on Jaccard distances.

        Args:
            summaries: List of DataViewSummary objects
            precomputed: Optional (valid_summaries, pairwise_similarities) from
                _compute_pairwise_jaccard to reuse distances already computed.

        Returns:
            List of DataViewCluster objects, or None if clustering fails
        """
        try:
            import numpy as np
            from scipy.cluster.hierarchy import fcluster, linkage
        except ImportError:
            self.logger.warning(
                "scipy not available - skipping clustering. Install with: uv pip install 'cja-auto-sdr[clustering]'",
            )
            return None

        if precomputed is not None:
            valid_summaries, pairwise = precomputed
        else:
            valid_summaries, pairwise = self._compute_pairwise_jaccard(summaries)

        if len(valid_summaries) < 2:
            self.logger.info("Not enough data views for clustering")
            return None

        n = len(valid_summaries)

        # SciPy consumes the upper triangle in row order. Build it directly
        # instead of allocating and then copying an n-by-n distance matrix.
        if isinstance(pairwise, _PairwiseJaccard):
            condensed_dist = np.frombuffer(pairwise.distances, dtype=float)
        else:
            condensed_dist = np.fromiter(
                (1 - pairwise[(i, j)] for i in range(n) for j in range(i + 1, n)),
                dtype=float,
                count=n * (n - 1) // 2,
            )

        # Perform hierarchical clustering
        try:
            Z = linkage(condensed_dist, method=self.config.cluster_method)
        except Exception as e:  # noqa: BLE001 - clustering is optional and should never fail the full org report.
            self.logger.warning("Clustering failed: %s", error_text(e))
            return None

        # Cut the tree at a fixed distance threshold of 0.5 (50% dissimilarity)
        threshold = 0.5
        labels = fcluster(Z, t=threshold, criterion="distance")

        # Build cluster objects
        cluster_members: dict[int, list[int]] = defaultdict(list)
        for idx, label in enumerate(labels):
            # fcluster labels are numpy int32, which json cannot serialize.
            cluster_members[int(label)].append(idx)

        clusters = []
        for cluster_id, member_indices in cluster_members.items():
            member_summaries = [valid_summaries[i] for i in member_indices]
            dv_ids = [s.data_view_id for s in member_summaries]
            dv_names = [s.data_view_name for s in member_summaries]

            # Compute cohesion (average within-cluster similarity)
            cohesion = 0.0
            if len(member_indices) > 1:
                similarities = []
                for i in range(len(member_indices)):
                    for j in range(i + 1, len(member_indices)):
                        idx_i, idx_j = member_indices[i], member_indices[j]
                        # Preserve the distance round trip used by the old matrix
                        # so four-decimal rounding stays stable at float boundaries.
                        distance_index = n * idx_i - idx_i * (idx_i + 1) // 2 + idx_j - idx_i - 1
                        distance = float(condensed_dist[distance_index])
                        similarities.append(1 - distance)
                cohesion = sum(similarities) / len(similarities) if similarities else 0.0

            # Infer cluster name from common prefix
            cluster_name = self._infer_cluster_name(dv_names)

            clusters.append(
                DataViewCluster(
                    cluster_id=cluster_id,
                    cluster_name=cluster_name,
                    data_view_ids=dv_ids,
                    data_view_names=dv_names,
                    cohesion_score=round(cohesion, 4),
                ),
            )

        # Sort by cluster size descending
        return sorted(clusters, key=lambda c: c.size, reverse=True)

    def _infer_cluster_name(self, names: list[str]) -> str | None:
        """Infer a cluster name from common prefixes of member names.

        Args:
            names: List of data view names in the cluster

        Returns:
            Inferred cluster name or None
        """
        if not names:
            return None
        if len(names) == 1:
            return names[0]

        # Find longest common prefix
        prefix = names[0]
        for name in names[1:]:
            while not name.startswith(prefix) and prefix:
                prefix = prefix[:-1]
            if not prefix:
                break

        # Clean up prefix (remove trailing separators)
        prefix = prefix.rstrip(" -_")

        if len(prefix) >= 3:
            return prefix

        # Try first word if no common prefix
        first_words = [n.split()[0] if n.split() else n for n in names]
        if len(set(first_words)) == 1:
            return first_words[0]

        return None

    def _generate_recommendations(
        self,
        summaries: list[DataViewSummary],
        index: dict[str, ComponentInfo],
        _distribution: ComponentDistribution,
        similarity_pairs: list[SimilarityPair] | None,
    ) -> list[dict[str, Any]]:
        """Generate governance recommendations based on analysis.

        Args:
            summaries: Data view summaries
            index: Component index
            _distribution: Component distribution
            similarity_pairs: Similarity matrix results

        Returns:
            List of recommendation dicts
        """
        recommendations = []

        # Build isolated components by data view
        isolated_by_dv: dict[str, list[str]] = {}
        for comp_id, info in index.items():
            if info.presence_count == 1:
                dv_id = next(iter(info.data_views))
                if dv_id not in isolated_by_dv:
                    isolated_by_dv[dv_id] = []
                isolated_by_dv[dv_id].append(comp_id)

        # Build name lookup for isolated-components recommendation
        name_by_id = {s.data_view_id: s.data_view_name for s in summaries}

        # Recommendation: Data views with many isolated components
        for dv_id, isolated in isolated_by_dv.items():
            if len(isolated) > self.config.isolated_review_threshold:
                dv_name = name_by_id.get(dv_id, "Unknown")
                recommendations.append(
                    {
                        "type": "review_isolated",
                        "severity": "medium",
                        "data_view": dv_id,
                        "data_view_name": dv_name,
                        "isolated_count": len(isolated),
                        "reason": f"Data view has {len(isolated)} components not used elsewhere. "
                        "Consider if these are needed or if this DV serves a specialized purpose.",
                    },
                )

        # Recommendation: High overlap pairs
        if similarity_pairs:
            recommendations.extend(
                {
                    "type": "review_overlap",
                    "severity": "high",
                    "data_view_1": pair.dv1_id,
                    "data_view_1_name": pair.dv1_name,
                    "data_view_2": pair.dv2_id,
                    "data_view_2_name": pair.dv2_name,
                    "similarity": pair.jaccard_similarity,
                    "reason": f"{pair.jaccard_similarity * 100:.0f}% similarity - "
                    "likely prod/staging pair or potential duplicate. Verify if intentional.",
                }
                for pair in similarity_pairs
                if pair.jaccard_similarity >= GOVERNANCE_MAX_OVERLAP_THRESHOLD
            )

        # Recommendation: Core component standardization
        total_successful = len([s for s in summaries if not s.has_error])
        if total_successful > 3:
            # Check for near-core components (in 70-99% of DVs but not all)
            near_core_count = 0
            for info in index.values():
                pct = info.presence_count / total_successful
                if 0.7 <= pct < 1.0:
                    near_core_count += 1

            if near_core_count > 5:
                recommendations.append(
                    {
                        "type": "standardization_opportunity",
                        "severity": "low",
                        "count": near_core_count,
                        "reason": f"{near_core_count} components are in 70-99% of data views. "
                        "Consider standardizing these across all data views.",
                    },
                )

        # Recommendation: Fetch errors
        error_count = len([s for s in summaries if s.has_error])
        if error_count > 0:
            recommendations.append(
                {
                    "type": "fetch_errors",
                    "severity": "high",
                    "count": error_count,
                    "reason": f"{error_count} data view(s) could not be analyzed due to errors. "
                    "Check permissions and data view status.",
                },
            )

        # Recommendation: High derived ratio (if component types enabled)
        if self.config.include_component_types:
            for summary in summaries:
                if summary.has_error:
                    continue
                total_components = summary.metric_count + summary.dimension_count
                derived_count = summary.derived_metric_count + summary.derived_dimension_count
                if total_components > 0 and derived_count / total_components > 0.5:
                    recommendations.append(
                        {
                            "type": "high_derived_ratio",
                            "severity": "low",
                            "data_view": summary.data_view_id,
                            "data_view_name": summary.data_view_name,
                            "derived_count": derived_count,
                            "total_count": total_components,
                            "ratio": round(derived_count / total_components, 2),
                            "reason": f"Data view has {derived_count}/{total_components} ({derived_count * 100 // total_components}%) derived components. "
                            "High derived ratios may indicate complex transformations or maintenance burden.",
                        },
                    )

        # Recommendation: Stale data views (if metadata enabled)
        if self.config.include_metadata:
            six_months_ago = datetime.now(UTC) - timedelta(days=180)
            for summary in summaries:
                if summary.has_error or not summary.modified:
                    continue
                try:
                    modified_date = datetime.fromisoformat(summary.modified)
                    if modified_date.tzinfo is None:
                        modified_date = modified_date.replace(tzinfo=UTC)
                except (ValueError, TypeError):
                    # The modified value is not an ISO date string, so its age is unknown
                    # and this data view gets no stale recommendation.
                    modified_date = None
                # Outside of the try block: a mistake in the comparison must not look like an unknown age.
                if modified_date is not None and modified_date < six_months_ago:
                    recommendations.append(
                        {
                            "type": "stale_data_view",
                            "severity": "low",
                            "data_view": summary.data_view_id,
                            "data_view_name": summary.data_view_name,
                            "modified": summary.modified,
                            "reason": f"Data view not modified since {summary.modified[:10]}. "
                            "Consider reviewing if still needed or if updates are required.",
                        },
                    )

            # Missing descriptions (unknown, not missing, where the metadata lookup failed)
            successful_summaries = [s for s in summaries if not s.has_error and not s.metadata_lookup_failed]
            no_desc_count = len([s for s in successful_summaries if not s.has_description])
            if successful_summaries and no_desc_count > 0 and no_desc_count >= len(successful_summaries) * 0.3:
                recommendations.append(
                    {
                        "type": "missing_descriptions",
                        "severity": "low",
                        "count": no_desc_count,
                        "reason": f"{no_desc_count} data view(s) have no description. "
                        "Adding descriptions improves discoverability and governance.",
                    },
                )

        # Recommendation: Drift in high-overlap pairs (if drift enabled)
        if self.config.include_drift and similarity_pairs:
            # Index the first review_overlap recommendation for each (dv1, dv2), in list
            # order, so each pair is one lookup instead of a scan of every recommendation.
            overlap_recs: dict[tuple[Any, Any], dict[str, Any]] = {}
            for rec in recommendations:
                if rec.get("type") == "review_overlap":
                    overlap_recs.setdefault((rec.get("data_view_1"), rec.get("data_view_2")), rec)
            for pair in similarity_pairs:
                drift_count = len(pair.only_in_dv1) + len(pair.only_in_dv2)
                if pair.jaccard_similarity >= GOVERNANCE_MAX_OVERLAP_THRESHOLD and drift_count > 0:
                    # Update existing overlap recommendation with drift info
                    overlap_rec = overlap_recs.get((pair.dv1_id, pair.dv2_id))
                    # The == re-check keeps ids that are not equal to themselves (NaN) unmatched, as before.
                    if (
                        overlap_rec is not None
                        and overlap_rec.get("data_view_1") == pair.dv1_id
                        and overlap_rec.get("data_view_2") == pair.dv2_id
                    ):
                        overlap_rec["drift_count"] = drift_count
                        overlap_rec["reason"] += f" Differs by {drift_count} components."

        return recommendations

    def _check_governance_thresholds(
        self,
        similarity_pairs: list[SimilarityPair] | None,
        distribution: ComponentDistribution,
        total_components: int,
    ) -> tuple[list[dict[str, Any]], bool]:
        _, violations = self._evaluate_governance_thresholds(similarity_pairs, distribution, total_components)
        return violations, bool(violations)

    def _evaluate_governance_thresholds(
        self,
        similarity_pairs: list[SimilarityPair] | None,
        distribution: ComponentDistribution,
        total_components: int,
        *,
        scope: dict[str, Any] | None = None,
        similarity_unavailable_reason: str | None = None,
    ) -> tuple[list[dict[str, Any]], list[dict[str, Any]]]:
        checks = []
        violations = []
        scope = scope or {}
        if self.config.duplicate_threshold is not None:
            # Zero pairs is no evidence when not one data view could be fetched.
            if scope.get("successful_data_views") == 0 and scope.get("failed_data_views"):
                similarity_pairs = None
                similarity_unavailable_reason = similarity_unavailable_reason or "no_data_views"
            actual = (
                sum(p.jaccard_similarity >= GOVERNANCE_MAX_OVERLAP_THRESHOLD for p in similarity_pairs)
                if similarity_pairs is not None
                else None
            )
            successful = scope.get("successful_data_views", 0)
            check = {
                "type": "duplicate_threshold",
                "status": "not_evaluated"
                if actual is None
                else ("fail" if actual > self.config.duplicate_threshold else "pass"),
                "threshold": self.config.duplicate_threshold,
                "actual": actual,
                "denominator": successful * (successful - 1) // 2,
                "denominator_type": "data_view_pairs",
                "scope": scope,
                "reason": (similarity_unavailable_reason or "similarity_unavailable") if actual is None else None,
            }
            checks.append(check)
            if check["status"] == "fail":
                violations.append(
                    {
                        "type": "duplicate_threshold_exceeded",
                        "threshold": self.config.duplicate_threshold,
                        "actual": actual,
                        "message": f"Found {actual} high-similarity pairs (>=90%), threshold is {self.config.duplicate_threshold}",
                    }
                )

        if self.config.isolated_threshold is not None:
            isolated_count = distribution.total_isolated
            isolated_pct = isolated_count / total_components if total_components > 0 else None
            check = {
                "type": "isolated_threshold",
                "status": "not_evaluated"
                if isolated_pct is None
                else ("fail" if isolated_pct > self.config.isolated_threshold else "pass"),
                "threshold": self.config.isolated_threshold,
                "actual": isolated_pct,
                "denominator": total_components,
                "denominator_type": "unique_components",
                "isolated_count": isolated_count,
                "scope": scope,
                "reason": "no_components" if isolated_pct is None else None,
            }
            checks.append(check)
            if isolated_pct is not None and check["status"] == "fail":
                violations.append(
                    {
                        "type": "isolated_threshold_exceeded",
                        "threshold": self.config.isolated_threshold,
                        "actual": round(isolated_pct, 4),
                        "isolated_count": isolated_count,
                        "total_components": total_components,
                        "message": f"Isolated components at {isolated_pct * 100:.1f}% ({isolated_count}/{total_components}), threshold is {self.config.isolated_threshold * 100:.1f}%",
                    }
                )

        return checks, violations

    def _audit_naming_conventions(self, component_index: dict[str, ComponentInfo]) -> dict[str, Any]:
        """Audit naming convention consistency (Feature 3).

        Detects:
        - snake_case vs camelCase vs PascalCase mixing
        - Prefix groupings (e.g., "evar_", "prop_")
        - Stale patterns (test, old, temp, dates)

        Args:
            component_index: Component index from analysis

        Returns:
            Dict with naming audit results
        """
        audit: dict[str, Any] = {
            "total_components": len(component_index),
            "case_styles": {"snake_case": 0, "camelCase": 0, "PascalCase": 0, "other": 0},
            "prefix_groups": {},
            "stale_patterns": [],
            "recommendations": [],
        }

        for comp_id, info in component_index.items():
            # Use name if available, otherwise use ID
            name = info.name or comp_id

            # Detect case style
            if "_" in name and name == name.lower():
                audit["case_styles"]["snake_case"] += 1
            elif name == name.upper():
                # All caps names like 'URL' and 'AM/PM' are neither PascalCase nor
                # snake_case (matches aa_auto_sdr).
                audit["case_styles"]["other"] += 1
            elif name and name[0].islower() and any(c.isupper() for c in name):
                audit["case_styles"]["camelCase"] += 1
            elif name and name[0].isupper() and any(c.isupper() for c in name[1:]):
                audit["case_styles"]["PascalCase"] += 1
            elif name and name[0].isupper() and name.isascii() and name.isalnum():
                # A single capitalized word (standard names like 'Sessions', 'Day') is valid
                # PascalCase; without this every data view reports its standard names as "other".
                audit["case_styles"]["PascalCase"] += 1
            else:
                audit["case_styles"]["other"] += 1

            # Detect prefix groupings
            if "/" in name:
                prefix = name.split("/")[0]
            elif "_" in name:
                prefix = name.split("_")[0]
            elif name and len(name) > 3:
                prefix = name[:3]
            else:
                prefix = "other"

            prefix_lower = prefix.lower()
            if prefix_lower not in audit["prefix_groups"]:
                audit["prefix_groups"][prefix_lower] = 0
            audit["prefix_groups"][prefix_lower] += 1

            # Detect stale patterns (using module-level compiled regexes)
            if _STALE_KEYWORDS_RE.search(name):
                audit["stale_patterns"].append(
                    {
                        "component_id": comp_id,
                        "name": name,
                        "pattern": "stale_keyword",
                        "data_views": sorted_snapshot_strings(info.data_views, limit=3),
                    },
                )
            elif _VERSION_SUFFIX_RE.search(name):
                audit["stale_patterns"].append(
                    {
                        "component_id": comp_id,
                        "name": name,
                        "pattern": "version_suffix",
                        "data_views": sorted_snapshot_strings(info.data_views, limit=3),
                    },
                )
            elif _DATE_PATTERN_RE.search(name):
                audit["stale_patterns"].append(
                    {
                        "component_id": comp_id,
                        "name": name,
                        "pattern": "date_pattern",
                        "data_views": sorted_snapshot_strings(info.data_views, limit=3),
                    },
                )

        # Generate recommendations
        styles = audit["case_styles"]
        dominant_style = max(styles.items(), key=lambda x: x[1])[0]
        non_dominant = sum(v for k, v in styles.items() if k != dominant_style and k != "other")
        if non_dominant > 5:
            audit["recommendations"].append(
                {
                    "type": "naming_inconsistency",
                    "severity": "low",
                    "message": f"Mixed naming conventions detected. Dominant style is {dominant_style}, "
                    f"but {non_dominant} components use different styles.",
                },
            )

        if audit["stale_patterns"]:
            audit["recommendations"].append(
                {
                    "type": "stale_naming_patterns",
                    "severity": "medium",
                    "count": len(audit["stale_patterns"]),
                    "message": f"Found {len(audit['stale_patterns'])} components with stale naming patterns "
                    "(test, old, temp, version suffixes, or date stamps).",
                },
            )

        return audit

    def _compute_owner_summary(self, summaries: list[DataViewSummary]) -> dict[str, Any]:
        """Compute statistics grouped by data view owner (Feature 5).

        Args:
            summaries: List of DataViewSummary objects

        Returns:
            Dict with owner-grouped statistics
        """
        owner_stats: dict[str, dict[str, Any]] = {}

        for summary in summaries:
            if summary.has_error:
                continue

            owner = summary.owner or "Unknown"
            owner_id = summary.owner_id or "unknown"

            if owner not in owner_stats:
                owner_stats[owner] = {
                    "owner_id": owner_id,
                    "data_view_count": 0,
                    "data_view_names": [],
                    "data_view_ids": [],
                    "total_metrics": 0,
                    "total_dimensions": 0,
                    "total_derived": 0,
                }

            stats = owner_stats[owner]
            stats["data_view_count"] += 1
            stats["data_view_names"].append(summary.data_view_name)
            stats["data_view_ids"].append(summary.data_view_id)
            stats["total_metrics"] += summary.metric_count
            stats["total_dimensions"] += summary.dimension_count
            stats["total_derived"] += summary.derived_metric_count + summary.derived_dimension_count

        # Compute averages
        for stats in owner_stats.values():
            dv_count = stats["data_view_count"]
            stats["avg_metrics_per_dv"] = round(stats["total_metrics"] / dv_count, 1) if dv_count > 0 else 0
            stats["avg_dimensions_per_dv"] = round(stats["total_dimensions"] / dv_count, 1) if dv_count > 0 else 0
            stats["avg_components_per_dv"] = (
                round((stats["total_metrics"] + stats["total_dimensions"]) / dv_count, 1) if dv_count > 0 else 0
            )

        return {
            "by_owner": owner_stats,
            "total_owners": len(owner_stats),
            "owners_sorted_by_dv_count": sorted(
                owner_stats.keys(),
                key=lambda o: owner_stats[o]["data_view_count"],
                reverse=True,
            ),
        }

    def _validate_cache_entries(
        self,
        data_views: list[DataViewPayload],
    ) -> tuple[list[DataViewPayload], list[DataViewSummary], int, int]:
        """Validate cached entries using modification timestamps from getDataViews() response.

        This uses a batch approach - the modification timestamps are already available
        in the data_views list from getDataViews(), so no additional API calls are needed.

        Args:
            data_views: List of data view dicts from getDataViews() (includes 'modified' field)

        Returns:
            Tuple of (dvs_to_fetch, valid_cached_summaries, valid_count, stale_count)
        """
        if not self.cache:
            return data_views, [], 0, 0

        to_fetch: list[DataViewPayload] = []
        valid_summaries = []
        valid_count = 0
        stale_count = 0

        required_flags = {
            "include_names": self.config.include_names,
            "include_metadata": self.config.include_metadata,
            "include_component_types": self.config.include_component_types,
        }

        for dv in data_views:
            dv_id = api_text(dv.get("id"))

            # Listing evidence and hydration share one full entry validation.
            current_modified = _listing_modified(dv)
            age_valid, cached = self.cache._lookup_validated(
                dv_id,
                self.config.cache_max_age_hours,
                required_flags=required_flags,
                current_modified=current_modified,
            )
            if not age_valid:
                to_fetch.append(dv)
                continue

            if cached:
                valid_summaries.append(_with_listing_name(cached, dv))
                valid_count += 1
            else:
                to_fetch.append(dv)
                stale_count += 1

        return to_fetch, valid_summaries, valid_count, stale_count

    def _detect_stale_components(self, component_index: dict[str, ComponentInfo]) -> list[dict[str, Any]]:
        """Detect components with stale naming patterns (Feature 6).

        Detects:
        - Keywords: test, old, temp, tmp, backup, copy, deprecated
        - Version suffixes: _v1, _v2, _V1
        - Date patterns: _20240101, _2024-01-01

        Args:
            component_index: Component index from analysis

        Returns:
            List of stale component entries
        """
        stale_components = []

        for comp_id, info in component_index.items():
            name = info.name or comp_id
            pattern_matched = None

            # Use module-level compiled regexes (shared with _audit_naming_conventions)
            if _STALE_KEYWORDS_RE.search(name):
                pattern_matched = "stale_keyword"
            elif _VERSION_SUFFIX_RE.search(name):
                pattern_matched = "version_suffix"
            elif _DATE_PATTERN_RE.search(name):
                pattern_matched = "date_pattern"

            if pattern_matched:
                stale_components.append(
                    {
                        "component_id": comp_id,
                        "name": name,
                        "type": info.component_type,
                        "pattern": pattern_matched,
                        "presence_count": info.presence_count,
                        "data_views": sorted_snapshot_strings(info.data_views, limit=5),
                    },
                )

        return stale_components
