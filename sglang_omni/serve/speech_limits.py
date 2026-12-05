# SPDX-License-Identifier: Apache-2.0
"""Shared request-size and timing limits for speech serving transports."""

from collections.abc import Mapping

MAX_VOICE_UPLOAD_BYTES = 10 * 1024 * 1024
_VOICE_UPLOAD_MULTIPART_OVERHEAD_BYTES = 64 * 1024
MAX_VOICE_UPLOAD_BODY_BYTES = (
    MAX_VOICE_UPLOAD_BYTES + _VOICE_UPLOAD_MULTIPART_OVERHEAD_BYTES
)

MAX_REFERENCE_AUDIO_BYTES = 10 * 1024 * 1024
_BASE64_ENCODED_REFERENCE_AUDIO_BYTES = ((MAX_REFERENCE_AUDIO_BYTES + 2) // 3) * 4


def reference_cache_key(cache_key: str) -> str:
    """Return the caller-supplied cache slot unchanged.

    Upstream API gateways already namespace reference keys per tenant, so
    re-hashing here would only break cross-transport cache hits.
    """
    return cache_key


def effective_max_reference_bytes(headers: Mapping[str, str] | None = None) -> int:
    """Per-request reference size limit, honoring trusted proxy overrides."""
    if headers:
        override = headers.get("x-max-reference-bytes", "")
        if override.isdigit():
            return int(override)
    return MAX_REFERENCE_AUDIO_BYTES

# note (Yucheng Hu): finished raw PCM stream outcomes kept for GET
# /v1/audio/speech/{request_id}; older ones are evicted first.
MAX_SPEECH_STREAM_OUTCOMES = 1024

SPEECH_WS_CONFIG_TIMEOUT_S = 10.0
MAX_SPEECH_WS_CONFIG_MESSAGE_BYTES = _BASE64_ENCODED_REFERENCE_AUDIO_BYTES + 1024 * 1024
MAX_SPEECH_WS_TEXT_MESSAGE_BYTES = 128 * 1024
