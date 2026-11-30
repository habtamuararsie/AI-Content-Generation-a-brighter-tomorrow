"""Cloudflare Workers AI (FLUX) image generation and token verification client."""

from __future__ import annotations

import base64
import binascii
import ssl
import time
from dataclasses import dataclass
from pathlib import Path
from typing import Any

from pipeline.config import PipelineConfig, validate_cloudflare_settings
from pipeline.logger import (
    ModelCallLogContext,
    RunLogEntry,
    prompt_digest_metadata,
    resolve_model_call_context,
    safe_append_run_log,
)
from pipeline.retry import (
    NonRetryableError,
    RetryableError,
    classify_http_status,
    parse_retry_after,
    run_with_retry,
)


@dataclass(frozen=True)
class ImageGenerationResult:
    """Metadata returned from generating one reference or keyframe PNG."""

    output_path: Path
    provider: str
    model: str
    width: int
    height: int
    seed: int
    estimated_cost_usd: float | None = None


def _perform_cloudflare_request(
    requests_mod: Any,
    method: str,
    url: str,
    *,
    headers: dict[str, str],
    timeout: int,
    **kwargs: Any,
) -> Any:
    """Execute a Cloudflare HTTP request and map transport/HTTP errors cleanly."""
    req_exc_mod = getattr(requests_mod, "exceptions", None)
    non_retryable_ssl_excs: tuple[type[BaseException], ...] = (ssl.SSLError,)
    transient_excs: tuple[type[BaseException], ...] = (TimeoutError, ConnectionError)
    if req_exc_mod is not None:
        ssl_exc_type = getattr(req_exc_mod, "SSLError", None)
        if isinstance(ssl_exc_type, type) and issubclass(ssl_exc_type, BaseException):
            non_retryable_ssl_excs = (*non_retryable_ssl_excs, ssl_exc_type)
        for name in ("Timeout", "ConnectionError", "ChunkedEncodingError"):
            exc_type = getattr(req_exc_mod, name, None)
            if isinstance(exc_type, type) and issubclass(exc_type, BaseException):
                transient_excs = (*transient_excs, exc_type)
    base_req_exc = getattr(req_exc_mod, "RequestException", None)

    try:
        if method == "GET":
            resp = requests_mod.get(url, headers=headers, timeout=timeout, **kwargs)
        else:
            resp = requests_mod.post(url, headers=headers, timeout=timeout, **kwargs)
    except non_retryable_ssl_excs as exc:
        raise NonRetryableError(f"Cloudflare SSL/TLS verification error: {exc}") from exc
    except transient_excs as exc:
        raise RetryableError(f"Transient Cloudflare network/timeout error: {exc}") from exc
    except Exception as exc:
        if isinstance(base_req_exc, type) and isinstance(exc, base_req_exc):
            raise NonRetryableError(f"Cloudflare request failed: {exc}") from exc
        raise

    if resp.status_code >= 400:
        resp_headers = getattr(resp, "headers", None) or {}
        retry_after = parse_retry_after(
            resp_headers.get("Retry-After") or resp_headers.get("retry-after")
        )
        err_payload: Any = None
        try:
            err_payload = resp.json()
        except Exception:
            err_payload = None
        classified = classify_http_status(
            resp.status_code,
            resp.text[:400],
            retry_after_sec=retry_after,
            payload=err_payload,
        )
        setattr(classified, "http_status", resp.status_code)
        raise classified

    return resp


def get_token_verify_url(account_id: str, token_type: str = "user") -> str:
    """Return the correct Cloudflare token verification endpoint.

    User-owned API tokens verify against `/client/v4/user/tokens/verify`.
    Account-owned API tokens verify against `/client/v4/accounts/{account_id}/tokens/verify`.
    """
    normalized = token_type.strip().lower()
    if normalized == "account":
        if not account_id:
            raise ValueError("account_id is required when verifying an account-owned token.")
        return f"https://api.cloudflare.com/client/v4/accounts/{account_id}/tokens/verify"
    if normalized == "user":
        return "https://api.cloudflare.com/client/v4/user/tokens/verify"
    raise ValueError(f"Unsupported token_type '{token_type}'. Expected 'user' or 'account'.")


def verify_cloudflare_token(config: PipelineConfig) -> dict[str, Any]:
    """Verify the configured Cloudflare API token without running inference."""
    require_acct = config.cloudflare_token_type == "account"
    issues = validate_cloudflare_settings(config, require_account_id=require_acct)
    if issues:
        raise NonRetryableError("Cloudflare configuration error:\n- " + "\n- ".join(issues))
    try:
        import requests  # type: ignore
    except ImportError as exc:
        raise NonRetryableError("requests package is required. Run `pip install -r requirements.txt`.") from exc

    url = get_token_verify_url(config.cloudflare_account_id, config.cloudflare_token_type)

    def _call() -> dict[str, Any]:
        resp = _perform_cloudflare_request(
            requests,
            "GET",
            url,
            headers={"Authorization": f"Bearer {config.cloudflare_api_token}"},
            timeout=20,
        )
        try:
            return resp.json()
        except ValueError as exc:
            raise NonRetryableError(f"Invalid JSON in Cloudflare verify response: {exc}") from exc

    return run_with_retry(_call)


def generate_flux_image(
    config: PipelineConfig,
    prompt: str,
    output_path: Path,
    width: int = 1024,
    height: int = 576,
    seed: int = 42,
    reference_images: list[Path] | None = None,
    model_override: str | None = None,
    log_context: ModelCallLogContext | None = None,
) -> ImageGenerationResult:
    """Call Cloudflare Workers AI FLUX endpoint (blocked unless `allow_paid_api=True`)."""
    if not config.allow_paid_api:
        raise NonRetryableError(
            "External Cloudflare Workers AI calls are blocked because ALLOW_PAID_API=false. "
            "Set ALLOW_PAID_API=true or pass explicit approval before generating images."
        )
    issues = validate_cloudflare_settings(config, require_account_id=True)
    if issues:
        raise NonRetryableError("Cloudflare configuration error:\n- " + "\n- ".join(issues))

    try:
        import requests  # type: ignore
    except ImportError as exc:
        raise NonRetryableError("requests package is required. Run `pip install -r requirements.txt`.") from exc

    model = model_override or config.image_model
    url = (
        f"https://api.cloudflare.com/client/v4/accounts/"
        f"{config.cloudflare_account_id}/ai/run/{model}"
    )
    refs = list((reference_images or [])[:4])
    is_klein = "flux-2-klein" in model
    request_parameters: dict[str, Any] = {
        "width": width,
        "height": height,
        "transport": "multipart_form_data" if is_klein else "json",
        "reference_count": len(refs),
        "reference_names": [p.name for p in refs],
        "timeout_sec": 120,
        **prompt_digest_metadata(prompt),
    }
    if is_klein:
        request_parameters["steps_omitted_in_request"] = True

    ctx = resolve_model_call_context(config, output_path, log_context)
    attempt_state = {"count": 0}

    def _call() -> bytes:
        attempt_state["count"] += 1
        attempt_num = attempt_state["count"]
        req_t0 = time.perf_counter()
        http_outcome = "not_started"
        http_status: int | None = None
        resp_outcome = "not_run"
        call_status = "attempt_failed"
        call_error: str | None = None
        extra_meta: dict[str, Any] = {"cost_status": "unknown_unreported_by_provider"}

        try:
            headers = {"Authorization": f"Bearer {config.cloudflare_api_token}"}
            if is_klein:
                # flux-2-klein requires multipart/form-data and fixed 4 steps (do not send steps)
                form_fields: list[tuple[str, tuple[None, str] | tuple[str, bytes, str]]] = [
                    ("prompt", (None, prompt)),
                    ("width", (None, str(width))),
                    ("height", (None, str(height))),
                    ("seed", (None, str(seed))),
                ]
                for idx, ref_path in enumerate(refs):
                    form_fields.append(
                        (f"image_{idx}", (ref_path.name, ref_path.read_bytes(), "image/png"))
                    )
                resp = _perform_cloudflare_request(
                    requests, "POST", url, headers=headers, files=form_fields, timeout=120
                )
            else:
                payload = {"prompt": prompt, "width": width, "height": height, "seed": seed}
                resp = _perform_cloudflare_request(
                    requests, "POST", url, headers=headers, json=payload, timeout=120
                )

            http_outcome = "http_ok"
            http_status = int(getattr(resp, "status_code", 200))
            content_type = str(resp.headers.get("content-type", ""))
            extra_meta["response_content_type"] = content_type[:100]

            if "application/json" in content_type:
                try:
                    data = resp.json()
                except ValueError as exc:
                    raise NonRetryableError(f"Invalid JSON in Cloudflare response: {exc}") from exc
                b64_img = data.get("result", {}).get("image")
                if not b64_img:
                    raise NonRetryableError(f"Unexpected Cloudflare JSON response: {data}")
                try:
                    img_bytes = base64.b64decode(b64_img)
                except (ValueError, binascii.Error) as exc:
                    raise NonRetryableError(f"Invalid base64 image in Cloudflare response: {exc}") from exc
            else:
                img_bytes = resp.content

            if not img_bytes:
                raise NonRetryableError("Cloudflare FLUX returned an empty image payload.")

            resp_outcome = "ok"
            call_status = "success"
            return img_bytes
        except Exception as exc:
            call_error = str(exc) or exc.__class__.__name__
            if http_outcome == "not_started":
                exc_status = getattr(exc, "http_status", None)
                if isinstance(exc_status, int):
                    http_outcome = "http_error"
                    http_status = exc_status
                else:
                    http_outcome = "transport_error"
                resp_outcome = "not_run"
                extra_meta["cost_status"] = "unknown_on_failed_attempt"
            else:
                resp_outcome = "failed"
            extra_meta["error_type"] = exc.__class__.__name__
            raise
        finally:
            req_latency = round(time.perf_counter() - req_t0, 4)
            extra_meta["http_outcome"] = http_outcome
            extra_meta["http_status"] = http_status
            extra_meta["response_processing_outcome"] = resp_outcome
            safe_append_run_log(
                ctx.logs_path,
                RunLogEntry(
                    run_id=ctx.run_id,
                    stage=ctx.stage,
                    shot_id=ctx.shot_id,
                    provider="cloudflare_workers_ai",
                    model=model,
                    status=call_status,
                    cache_hit=False,
                    seed=seed,
                    latency_sec=req_latency,
                    estimated_cost_usd=None,
                    actual_hardware="cloudflare_serverless",
                    error=call_error,
                    metadata=extra_meta,
                    record_type="model_call",
                    attempt=attempt_num,
                    parameters=request_parameters,
                ),
                extra_secrets=ctx.extra_secrets,
            )

    image_bytes = run_with_retry(_call)
    output_path.parent.mkdir(parents=True, exist_ok=True)
    output_path.write_bytes(image_bytes)
    return ImageGenerationResult(
        output_path=output_path,
        provider="cloudflare_workers_ai",
        model=model,
        width=width,
        height=height,
        seed=seed,
        estimated_cost_usd=None,
    )
