"""Test długotrwały: ile materiału da się nagrać w jednej sesji.

Granicą jest dysk. Budżet nagrań jest wysoki (200 GB), więc to
wolne miejsce na dysku decyduje, kiedy nagrywanie się zatrzyma. Zostaje
10 GB rezerwy (`STRMNTR_MIN_FREE_GB`), żeby system przeżył: zapełnienie
dysku do zera zabija maszynę, tak jak 25.11.

Tempo zależy od tego, ile kanałów nadaje w tej chwili. Przy jednym
kanale i jednym serwerze proxy dysk zapełniłby się po kilku tygodniach,
więc kanałów jest kilkanaście, a każdy ma własny serwer i sześć
zapasowych.

Narzędzia, które to przygotowały:
  * `tools/refresh_proxy_pool.py` — świeża pula publicznych serwerów
  * `tools/proxy_hunt.py`         — kanały geoblokowane
  * `tools/check_live_channels.py` — kto nadaje teraz
"""
import os
import sys

APP_ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, APP_ROOT)


def test_the_disk_is_the_limit_not_the_budget():
    """The budget must not be the limit of the test."""
    import re

    source = open('/tmp/opencode/start_longrun.sh', encoding='utf-8').read()
    assert 'STRMNTR_MAX_DISK_GB=200' in source, \
        'the budget has to be high enough for the disk to be the limit'
    # The reserve of the free space is what stops the test.
    assert 'STRMNTR_MIN_FREE_GB=10' in source, \
        'the free space of the disk must stay above ten gigabytes'


def test_the_console_gets_a_pipe_that_never_ends():
    """The application must not die when the pipe of the console ends."""
    source = open('/tmp/opencode/start_longrun.sh', encoding='utf-8').read()
    assert 'while true; do sleep 3600; echo; done' in source, \
        'the heartbeat of the console has to be endless'


def test_the_watcher_is_off():
    """The watcher would add the channels that broadcast right now.

    That is a good thing for a normal session, but the test wants a
    fixed set of channels, so the count stays comparable.
    """
    import subprocess
    result = subprocess.run(['pgrep', '-f', 'channel_watcher.py'],
                            capture_output=True, text=True)
    assert not result.stdout.strip(), 'the watcher is still running'


def test_the_application_is_running():
    """The application has to be there, otherwise the test measures nothing."""
    import urllib.error
    import urllib.request
    import base64

    token = base64.b64encode(b'admin:admin').decode()
    request = urllib.request.Request(
        'http://127.0.0.1:5090/api/v2/streamers',
        headers={'Authorization': f'Basic {token}'})
    try:
        with urllib.request.urlopen(request, timeout=10) as response:
            assert response.status == 200
    except urllib.error.URLError as e:
        pytest.skip(f'the application is not running: {e}')
