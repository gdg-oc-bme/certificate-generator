import json
import subprocess
import sys
import textwrap

import pytest


@pytest.mark.parametrize('stall, code', [(False, 1), (True, 124)])
def test_offline_smoke_failure_exits_with_diagnostic_and_no_dialog(tmp_path, stall, code):
    output = tmp_path / 'smoke'
    script = textwrap.dedent(f'''
        from pathlib import Path
        import sys
        import time
        import GUI
        import distributionJournal
        import officialProfile
        from PIL import PdfParser
        import packagingSmoke

        def fail(*args):
            (Path(sys.argv[1]) / 'callback-entered').touch()
            if {stall!r}:
                time.sleep(20)
            raise RuntimeError('private exception text')

        packagingSmoke._exercise_widgets = fail
        if {stall!r}:
            packagingSmoke.SMOKE_TIMEOUT = 2
        sys.exit(packagingSmoke.main([sys.argv[1]], GUI))
    ''')
    result = subprocess.run([sys.executable, '-B', '-c', script, str(output)],
                            capture_output=True, text=True, timeout=30)
    assert result.returncode == code, result.stderr
    assert (output / 'callback-entered').is_file()
    data = json.loads((output / 'smoke-result.json').read_text('utf-8'))
    assert data['status'] == 'failed' and data['stage'] == 'desktop_navigation'
    assert data['error_type'] == ('TimeoutError' if stall else 'RuntimeError')
    assert 'private exception text' not in result.stderr
    assert 'private exception text' not in repr(data)
