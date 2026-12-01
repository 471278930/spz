from pathlib import Path

from tests.fakes import AUTO_CFG, CFG

REPO = Path(__file__).resolve().parent.parent


def test_tests_never_write_into_the_real_logs_folder():
    # Tests that leave ``log_dir`` at its relative default would otherwise drop diagnostic frames
    # (absent-*.png, silver-mismatch-*.png, aim-fail-*.png) into the operator's own logs/diag.
    for cfg in (CFG, AUTO_CFG):
        assert not Path(cfg.log_dir).resolve().is_relative_to(REPO)
