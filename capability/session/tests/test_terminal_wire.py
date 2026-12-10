"""Malformed requests stay on the real native version-one event wire."""
from capability.tests.native_support import NativeKernel


def test_server_error_is_a_versioned_kernel_event(tmp_path):
    with NativeKernel(tmp_path) as kernel:
        failed = kernel.request('')
        assert failed['kind'] == 'command.failed'
        assert failed['version'] == 1
        assert failed['seq'] >= 1
        assert failed['data']['error']['message'] == 'request must include command'
