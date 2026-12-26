"""The certificate fingerprint fetch runs in Home Assistant's event loop."""

import ssl
from unittest.mock import patch

import pytest

from custom_components.openmixpad.api import MixpadError, async_fetch_cert_sha256


async def test_fetching_the_fingerprint_reads_no_ca_store() -> None:
    """Loading the system CA store is disk I/O, which would block the loop."""
    with (
        patch.object(ssl.SSLContext, "load_default_certs") as load_certs,
        patch.object(ssl.SSLContext, "set_default_verify_paths") as verify_paths,
        patch("asyncio.open_connection", side_effect=OSError("unreachable")) as connect,
        pytest.raises(MixpadError),
    ):
        await async_fetch_cert_sha256("mixpad.invalid", 443)

    load_certs.assert_not_called()
    verify_paths.assert_not_called()
    context = connect.call_args.kwargs["ssl"]
    assert context.verify_mode is ssl.CERT_NONE
