"""Batch processing orchestration for SDR execution."""

# ruff: noqa: T201

from __future__ import annotations

import sys
import time
import uuid
from concurrent.futures import Future
from pathlib import Path
from types import ModuleType
from typing import TYPE_CHECKING, Any

from cja_auto_sdr.core.config import APITuningConfig, CircuitBreakerConfig
from cja_auto_sdr.core.error_output import errors_as_json, report_error, report_failed_result
from cja_auto_sdr.core.exceptions import error_text
from cja_auto_sdr.core.lazy import LazyModule
from cja_auto_sdr.core.logging import emit_diagnostic
from cja_auto_sdr.core.pools import cancel_on_error, interrupts_held_back
from cja_auto_sdr.core.text import cut_text
from cja_auto_sdr.pipeline.models import BatchConfig

__all__ = ["BatchProcessor"]


def _generator_module() -> ModuleType:
    """Return the generator module. Tests replace this function to put a stand-in there."""
    from cja_auto_sdr import generator as _generator

    return _generator


if TYPE_CHECKING:
    from cja_auto_sdr import generator
    from cja_auto_sdr.pipeline.models import ProcessingResult
else:
    generator = LazyModule(__name__, "_generator_module")


class BatchProcessor:
    """
    Process multiple data views in parallel using multiprocessing.

    This implementation continues to route runtime dependencies through
    ``cja_auto_sdr.generator`` so generator-targeted patches remain valid.
    """

    def __init__(
        self,
        config_file: str = "config.json",
        output_dir: str = ".",
        workers: int = 4,
        continue_on_error: bool = False,
        log_level: str = "INFO",
        log_format: str = "text",
        output_format: str = "excel",
        enable_cache: bool = False,
        cache_size: int = 1000,
        cache_ttl: int = 3600,
        quiet: bool = False,
        skip_validation: bool = False,
        max_issues: int = 0,
        clear_cache: bool = False,
        show_timings: bool = False,
        metrics_only: bool = False,
        dimensions_only: bool = False,
        profile: str | None = None,
        shared_cache: bool = False,
        api_tuning_config: APITuningConfig | None = None,
        circuit_breaker_config: CircuitBreakerConfig | None = None,
        include_derived_inventory: bool = False,
        include_calculated_metrics: bool = False,
        include_segments_inventory: bool = False,
        inventory_only: bool = False,
        inventory_order: list[str] | None = None,
        quality_report_only: bool = False,
        allow_partial: bool = False,
        production_mode: bool = False,
        notion_force_new: bool = False,
        notion_database_id: str | None = None,
        notion_create_database: bool = False,
        json_typed: bool = False,
        fail_on_quality: str | None = None,
        batch_config: BatchConfig | None = None,
        log_to_stderr: bool = False,
    ):

        if batch_config is None:
            batch_config = BatchConfig(
                config_file=config_file,
                output_dir=output_dir,
                workers=workers,
                continue_on_error=continue_on_error,
                log_level=log_level,
                log_format=log_format,
                output_format=output_format,
                enable_cache=enable_cache,
                cache_size=cache_size,
                cache_ttl=cache_ttl,
                quiet=quiet,
                skip_validation=skip_validation,
                max_issues=max_issues,
                clear_cache=clear_cache,
                show_timings=show_timings,
                metrics_only=metrics_only,
                dimensions_only=dimensions_only,
                profile=profile,
                shared_cache=shared_cache,
                api_tuning_config=api_tuning_config,
                circuit_breaker_config=circuit_breaker_config,
                include_derived_inventory=include_derived_inventory,
                include_calculated_metrics=include_calculated_metrics,
                include_segments_inventory=include_segments_inventory,
                inventory_only=inventory_only,
                inventory_order=inventory_order,
                quality_report_only=quality_report_only,
                allow_partial=allow_partial,
                production_mode=production_mode,
                notion_force_new=notion_force_new,
                notion_database_id=notion_database_id,
                notion_create_database=notion_create_database,
                json_typed=json_typed,
                fail_on_quality=fail_on_quality,
                log_to_stderr=log_to_stderr,
            )

        self.config_file = batch_config.config_file
        self.output_dir = batch_config.output_dir
        self.clear_cache = batch_config.clear_cache
        self.show_timings = batch_config.show_timings
        self.metrics_only = batch_config.metrics_only
        self.dimensions_only = batch_config.dimensions_only
        self.workers = batch_config.workers
        self.continue_on_error = batch_config.continue_on_error
        self.log_level = batch_config.log_level
        self.log_format = batch_config.log_format
        self.output_format = batch_config.output_format
        self.enable_cache = batch_config.enable_cache
        self.cache_size = batch_config.cache_size
        self.cache_ttl = batch_config.cache_ttl
        self.quiet = batch_config.quiet
        self.skip_validation = batch_config.skip_validation
        self.max_issues = batch_config.max_issues
        self.profile = batch_config.profile
        self.shared_cache_enabled = batch_config.shared_cache
        self.api_tuning_config = batch_config.api_tuning_config
        self.circuit_breaker_config = batch_config.circuit_breaker_config
        self.include_derived_inventory = batch_config.include_derived_inventory
        self.include_calculated_metrics = batch_config.include_calculated_metrics
        self.include_segments_inventory = batch_config.include_segments_inventory
        self.inventory_only = batch_config.inventory_only
        self.inventory_order = batch_config.inventory_order
        self.quality_report_only = batch_config.quality_report_only
        self.allow_partial = batch_config.allow_partial
        self.production_mode = batch_config.production_mode
        self.notion_force_new = batch_config.notion_force_new
        self.notion_database_id = batch_config.notion_database_id
        self.notion_create_database = batch_config.notion_create_database
        self.json_typed = batch_config.json_typed
        self.fail_on_quality = batch_config.fail_on_quality
        self.log_to_stderr = batch_config.log_to_stderr
        self.batch_id = str(uuid.uuid4())[:8]
        logging_kwargs: dict[str, Any] = {}
        if self.log_to_stderr:
            # --agent-mode: keep stdout free of batch-level log records.
            logging_kwargs["stream"] = sys.stderr
        base_logger = generator.setup_logging(
            batch_mode=True, log_level=self.log_level, log_format=self.log_format, **logging_kwargs
        )
        self.logger = generator.with_log_context(base_logger, run_mode="batch", batch_id=self.batch_id)
        self.logger.info("Batch ID: %s", self.batch_id)

        try:
            Path(self.output_dir).mkdir(parents=True, exist_ok=True)
        except PermissionError as e:
            raise generator.OutputError(
                f"Permission denied creating output directory: {self.output_dir}. "
                "Check that you have write permissions for the parent directory.",
            ) from e
        except OSError as e:
            raise generator.OutputError(
                f"Cannot create output directory '{self.output_dir}': {e}. "
                "Verify the path is valid and the disk has available space.",
            ) from e

        # Last, because the cache is a process of its own, and only process_batch() ends it.
        self._shared_cache = None
        if self.shared_cache_enabled and self.enable_cache and not self.skip_validation:
            self._shared_cache = generator.SharedValidationCache(max_size=self.cache_size, ttl_seconds=self.cache_ttl)
            self.logger.info("[%s] Shared validation cache enabled (max_size=%s)", self.batch_id, self.cache_size)

    def process_batch(self, data_view_ids: list[str]) -> dict[str, Any]:
        """Process multiple data views in parallel."""

        self.logger.info("=" * generator.BANNER_WIDTH)
        self.logger.info("[%s] BATCH PROCESSING START", self.batch_id)
        self.logger.info("=" * generator.BANNER_WIDTH)
        self.logger.info("[%s] Data views to process: %s", self.batch_id, len(data_view_ids))
        self.logger.info("[%s] Parallel workers: %s", self.batch_id, self.workers)
        self.logger.info("[%s] Continue on error: %s", self.batch_id, self.continue_on_error)
        self.logger.info("[%s] Output directory: %s", self.batch_id, self.output_dir)
        self.logger.info("[%s] Output format: %s", self.batch_id, self.output_format)
        self.logger.info("=" * generator.BANNER_WIDTH)

        batch_start_time = time.monotonic()
        results: dict[str, Any] = {
            "successful": [],
            "failed": [],
            "not_processed": [],  # IDs of the data views that a stop after a failure took out of the queue
            "total": len(data_view_ids),
            "total_duration": 0,
        }

        worker_args = [
            generator.WorkerArgs(
                data_view_id=dv_id,
                config_file=self.config_file,
                output_dir=self.output_dir,
                log_level=self.log_level,
                log_format=self.log_format,
                output_format=self.output_format,
                enable_cache=self.enable_cache,
                cache_size=self.cache_size,
                cache_ttl=self.cache_ttl,
                quiet=self.quiet,
                skip_validation=self.skip_validation,
                max_issues=self.max_issues,
                clear_cache=self.clear_cache,
                show_timings=self.show_timings,
                metrics_only=self.metrics_only,
                dimensions_only=self.dimensions_only,
                profile=self.profile,
                shared_cache=self._shared_cache,
                api_tuning_config=self.api_tuning_config,
                circuit_breaker_config=self.circuit_breaker_config,
                include_derived_inventory=self.include_derived_inventory,
                include_calculated_metrics=self.include_calculated_metrics,
                include_segments_inventory=self.include_segments_inventory,
                inventory_only=self.inventory_only,
                inventory_order=self.inventory_order,
                quality_report_only=self.quality_report_only,
                allow_partial=self.allow_partial,
                production_mode=self.production_mode,
                batch_id=self.batch_id,
                notion_force_new=self.notion_force_new,
                notion_database_id=self.notion_database_id,
                notion_create_database=self.notion_create_database,
                json_typed=self.json_typed,
                fail_on_quality=self.fail_on_quality,
                log_to_stderr=self.log_to_stderr,
            )
            for dv_id in data_view_ids
        ]

        try:
            with cancel_on_error(generator.ProcessPoolExecutor(max_workers=self.workers)) as executor:
                with interrupts_held_back():  # submit() starts the worker processes.
                    future_to_dv = {
                        executor.submit(generator.process_single_dataview_worker, wa): wa.data_view_id
                        for wa in worker_args
                    }

                with generator.tqdm(
                    total=len(data_view_ids),
                    desc="Processing data views",
                    unit="view",
                    bar_format="{l_bar}{bar}| {n_fmt}/{total_fmt} [{elapsed}<{remaining}, {rate_fmt}]",
                    disable=self.quiet or None,  # None: no bar when the stream is not a terminal
                ) as pbar:
                    handled: set[Future[ProcessingResult]] = set()
                    stop_warned: list[bool] = []

                    def _warn_stop(message: str) -> None:
                        """Log the stop warning for the first failure only."""
                        if not stop_warned:
                            stop_warned.append(True)
                            self.logger.warning(message, self.batch_id)

                    def _record(future: Future[ProcessingResult]) -> bool:
                        """Record one finished future; return True when the batch should stop."""
                        handled.add(future)
                        dv_id = future_to_dv[future]
                        try:
                            result = future.result()

                            if result.success:
                                results["successful"].append(result)
                                pbar.set_postfix_str(f"✓ {cut_text(dv_id, 20)}", refresh=True)
                                self.logger.info("[%s] ✓ %s: SUCCESS (%.1fs)", self.batch_id, dv_id, result.duration)
                                return False

                            results["failed"].append(result)
                            pbar.set_postfix_str(f"✗ {cut_text(dv_id, 20)}", refresh=True)
                            self.logger.error("[%s] ✗ %s: FAILED - %s", self.batch_id, dv_id, result.error_message)

                            if not self.continue_on_error:
                                _warn_stop(
                                    "[%s] Stopping batch processing due to error (use --continue-on-error to continue)"
                                )
                                return True
                            return False

                        except Exception as e:  # Intentional: batch worker resilience boundary
                            is_expected = isinstance(e, generator.RECOVERABLE_BATCH_WORKER_EXCEPTIONS)
                            prefix = "EXCEPTION" if is_expected else "UNEXPECTED EXCEPTION"
                            self.logger.error("[%s] ✗ %s: %s - %s", self.batch_id, dv_id, prefix, error_text(e))
                            if not is_expected:
                                self.logger.debug("Unexpected batch worker error", exc_info=True)
                            results["failed"].append(
                                generator.ProcessingResult(
                                    data_view_id=dv_id,
                                    data_view_name="Unknown",
                                    success=False,
                                    duration=0,
                                    error_message=error_text(e),
                                    failure_code=generator.FAILURE_CODE_BATCH_WORKER_EXCEPTION,
                                    failure_reason=f"batch_worker_exception:{type(e).__name__}",
                                ),
                            )

                            if not self.continue_on_error:
                                _warn_stop("[%s] Stopping batch processing due to error")
                                return True
                            return False

                    def _stop_and_collect_running() -> None:
                        """Cancel queued futures, then record those already running (cancel() is False).

                        Blocks on running workers like the executor's own ``with`` exit would.
                        """
                        cancelled = {f: f.cancel() for f in future_to_dv}
                        results["not_processed"] = [future_to_dv[f] for f in future_to_dv if cancelled[f]]
                        for f in [
                            f for f, was_cancelled in cancelled.items() if not was_cancelled and f not in handled
                        ]:
                            _record(f)
                            pbar.update(1)

                    try:
                        for future in generator.as_completed(future_to_dv):
                            if _record(future):
                                _stop_and_collect_running()
                                break

                            pbar.update(1)
                    except (KeyboardInterrupt, SystemExit):
                        self.logger.warning("[%s] Interrupted - cancelling remaining tasks...", self.batch_id)
                        for pending in future_to_dv:
                            pending.cancel()
                        raise  # cancel_on_error() then waits for the workers that still run.
        finally:
            if self._shared_cache is not None:
                cache_stats = self._shared_cache.get_statistics()
                self.logger.info(
                    "[%s] Shared cache stats: %s hits, %s misses (%.1f%% hit rate)",
                    self.batch_id,
                    cache_stats["hits"],
                    cache_stats["misses"],
                    cache_stats["hit_rate"],
                )
                emit_diagnostic(
                    self.logger,
                    "shared_cache_summary",
                    "resource",
                    hits=cache_stats["hits"],
                    misses=cache_stats["misses"],
                    hit_rate=cache_stats["hit_rate"],
                    size=cache_stats.get("size", 0),
                    evictions=cache_stats.get("evictions", 0),
                )
                self._shared_cache.shutdown()
                self._shared_cache = None

        results["total_duration"] = time.monotonic() - batch_start_time
        self.print_summary(results)
        return results

    def print_summary(self, results: dict[str, Any]) -> None:
        """Print detailed batch processing summary with color-coded output."""

        total = results["total"]
        successful_count = len(results["successful"])
        failed_count = len(results["failed"])
        success_rate = (successful_count / total * 100) if total > 0 else 0
        total_duration = results["total_duration"]
        avg_duration = (total_duration / total) if total > 0 else 0
        total_file_size = sum(r.file_size_bytes for r in results["successful"])
        total_size_formatted = generator.format_file_size(total_file_size)

        self.logger.info("")
        self.logger.info("=" * generator.BANNER_WIDTH)
        self.logger.info("[%s] BATCH PROCESSING SUMMARY", self.batch_id)
        self.logger.info("=" * generator.BANNER_WIDTH)
        self.logger.info("[%s] Total data views: %s", self.batch_id, total)
        self.logger.info("[%s] Successful: %s", self.batch_id, successful_count)
        self.logger.info("[%s] Failed: %s", self.batch_id, failed_count)
        self.logger.info("[%s] Success rate: %.1f%%", self.batch_id, success_rate)
        self.logger.info("[%s] Total output size: %s", self.batch_id, total_size_formatted)
        self.logger.info("[%s] Total duration: %.1fs", self.batch_id, total_duration)
        self.logger.info("[%s] Average per data view: %.1fs", self.batch_id, avg_duration)
        if total_duration > 0:
            throughput = total / total_duration
            self.logger.info("[%s] Throughput: %.2f views/second", self.batch_id, throughput)
        self.logger.info("=" * generator.BANNER_WIDTH)

        # --quiet suppresses everything except errors: only failed data views print, on stderr.
        def _say(*print_args: Any, **print_kwargs: Any) -> None:
            if not self.quiet:
                print(*print_args, **print_kwargs)

        failure_stream = sys.stderr if self.quiet else sys.stdout

        _say()
        _say("=" * generator.BANNER_WIDTH)
        _say(generator.ConsoleColors.bold("BATCH PROCESSING SUMMARY"))
        _say("=" * generator.BANNER_WIDTH)
        _say(f"Total data views: {total}")
        _say(f"Successful: {generator.ConsoleColors.success(str(successful_count))}")
        if failed_count > 0:
            _say(f"Failed: {generator.ConsoleColors.error(str(failed_count))}")
        else:
            _say(f"Failed: {failed_count}")
        _say(f"Success rate: {generator.ConsoleColors.status(success_rate == 100, f'{success_rate:.1f}%')}")
        _say(f"Total output size: {total_size_formatted}")
        _say(f"Total duration: {total_duration:.1f}s")
        _say(f"Average per data view: {avg_duration:.1f}s")
        if total_duration > 0:
            throughput = total / total_duration
            _say(f"Throughput: {throughput:.2f} views/second")
        _say()

        if results["successful"]:
            _say(generator.ConsoleColors.success("Successful Data Views:"))
            self.logger.info("")
            self.logger.info("Successful Data Views:")
            for result in results["successful"]:
                size_str = result.file_size_formatted
                line = f"{result.data_view_id:20s}  {result.data_view_name or 'Unknown':30s}  {size_str:>10s}  {result.duration:5.1f}s"
                _say(f"  {generator.ConsoleColors.success('✓')} {line}")
                self.logger.info(
                    "  ✓ %-20s  %-30s  %10s  %5.1fs",
                    result.data_view_id,
                    result.data_view_name or "Unknown",
                    size_str,
                    result.duration,
                )
            _say()
            self.logger.info("")

        if results["failed"] and errors_as_json():
            for result in results["failed"]:
                report_failed_result(result)

        if results["failed"] and not (self.quiet and errors_as_json()):
            print(generator.ConsoleColors.error("Failed Data Views:"), file=failure_stream)
            self.logger.info("Failed Data Views:")
            for result in results["failed"]:
                line = f"{result.data_view_id:20s}  {result.error_message}"
                print(f"  {generator.ConsoleColors.error('✗')} {line}", file=failure_stream)
                self.logger.info("  ✗ %-20s  %s", result.data_view_id, result.error_message)
            _say()
            self.logger.info("")

        not_processed = results.get("not_processed", [])
        if not_processed:
            reason = "not processed, because the batch stopped at a failure"
            self.logger.warning("[%s] %s: %s", self.batch_id, reason, ", ".join(not_processed))
            if errors_as_json():
                for dv_id in not_processed:
                    report_error(f"{dv_id} - {reason}", error_type="not_processed", data_view_id=dv_id)
            if not (self.quiet and errors_as_json()):
                print(generator.ConsoleColors.warning(f"Data views {reason}:"), file=failure_stream)
                for dv_id in not_processed:
                    print(f"  - {dv_id}", file=failure_stream)
                _say()

        _say("=" * generator.BANNER_WIDTH)
        self.logger.info("=" * generator.BANNER_WIDTH)

        if total > 0 and total_duration > 0:
            throughput = (total / total_duration) * 60
            _say(f"Throughput: {throughput:.1f} data views per minute")
            _say("=" * generator.BANNER_WIDTH)
            self.logger.info("Throughput: %.1f data views per minute", throughput)
            self.logger.info("=" * generator.BANNER_WIDTH)
