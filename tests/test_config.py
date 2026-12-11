from pathlib import Path

import pytest

from mhxy_trade.config import Config, ConfigError


def write(tmp_path, text, name="config.toml"):
    path = tmp_path / name
    path.write_text(text, encoding="utf-8")
    return path


def test_auto_requires_max_total(tmp_path):
    path = write(tmp_path, 'mode = "auto"\nmax_silver_digits = 8\n')
    with pytest.raises(ConfigError) as e:
        Config.load(path)
    assert "max_total" in str(e.value)


def test_auto_requires_max_silver_digits(tmp_path):
    path = write(tmp_path, 'mode = "auto"\nmax_total = 50000\n')
    with pytest.raises(ConfigError) as e:
        Config.load(path)
    assert "max_silver_digits" in str(e.value)


def test_auto_requires_both_caps_names_both(tmp_path):
    with pytest.raises(ConfigError) as e:
        Config.load(write(tmp_path, 'mode = "auto"\n'))
    message = str(e.value)
    assert "max_total" in message and "max_silver_digits" in message


def test_direct_auto_construction_without_caps_is_refused():
    with pytest.raises(ConfigError) as e:
        Config(mode="auto", max_total=None, max_silver_digits=None)
    assert "max_total" in str(e.value)


def test_direct_auto_construction_with_caps_is_allowed():
    cfg = Config(mode="auto", max_total=50000, max_silver_digits=8)
    assert cfg.mode == "auto"


@pytest.mark.parametrize("mode", ["observe", "fill"])
def test_non_auto_modes_may_leave_caps_unset(tmp_path, mode):
    loaded = Config.load(write(tmp_path, f'mode = "{mode}"\n'))
    assert loaded == Config(mode=mode)
    assert loaded.max_total is None and loaded.max_silver_digits is None


def test_missing_mode_is_an_error(tmp_path):
    with pytest.raises(ConfigError) as e:
        Config.load(write(tmp_path, "max_total = 100\n"))
    assert "mode" in str(e.value)


def test_unknown_key_is_an_error_naming_it(tmp_path):
    path = write(tmp_path, 'mode = "observe"\nmax_totl = 100\n')
    with pytest.raises(ConfigError) as e:
        Config.load(path)
    assert "max_totl" in str(e.value)


def test_unknown_mode_value_is_an_error(tmp_path):
    with pytest.raises(ConfigError) as e:
        Config.load(write(tmp_path, 'mode = "全自动"\n'))
    assert "mode" in str(e.value)


def test_defaults_when_keys_omitted(tmp_path):
    cfg = Config.load(write(tmp_path, 'mode = "fill"\n'))
    assert cfg == Config(
        mode="fill",
        max_total=None,
        max_silver_digits=None,
        wait_confirm_s=60,
        step_timeout_s=5,
        settle_s=0.3,
        finalize_timeout_s=30,
        foreground_wait_s=10,
        stop_hotkey="ctrl+alt+f12",
        data_dir=Path("data"),
        log_dir=Path("logs"),
        tooltip_lines={},
    )
    assert cfg.tooltip_lines == {}
    assert cfg.data_dir == Path("data") and cfg.log_dir == Path("logs")


def test_every_value_is_loaded(tmp_path):
    path = write(tmp_path, """\
mode = "auto"
max_total = 50000
max_silver_digits = 7
wait_confirm_s = 10.5
step_timeout_s = 2
settle_s = 0.1
finalize_timeout_s = 12
foreground_wait_s = 7
stop_hotkey = "ctrl+f9"
trade_kind = "items"
data_dir = "d:/data"
log_dir = "d:/logs"

[tooltip_lines]
"魔兽要诀" = [0, -1]
"九眼天珠" = [1]
""")
    cfg = Config.load(path)
    assert cfg.mode == "auto"
    assert (cfg.max_total, cfg.max_silver_digits) == (50000, 7)
    assert cfg.wait_confirm_s == 10.5
    assert cfg.step_timeout_s == 2.0 and isinstance(cfg.step_timeout_s, float)
    assert cfg.settle_s == 0.1
    assert cfg.finalize_timeout_s == 12.0
    assert cfg.foreground_wait_s == 7.0 and isinstance(cfg.foreground_wait_s, float)
    assert cfg.stop_hotkey == "ctrl+f9"
    assert cfg.trade_kind == "items"
    assert cfg.data_dir == Path("d:/data") and cfg.log_dir == Path("d:/logs")
    assert cfg.tooltip_lines == {"魔兽要诀": (0, -1), "九眼天珠": (1,)}


@pytest.mark.parametrize("line,key", [
    ('max_total = "50000"', "max_total"),
    ("max_total = true", "max_total"),
    ("max_total = 0", "max_total"),
    ("max_total = -1", "max_total"),
    ("max_silver_digits = 0", "max_silver_digits"),
    ('wait_confirm_s = "60"', "wait_confirm_s"),
    ("settle_s = -0.1", "settle_s"),
    ("foreground_wait_s = -1", "foreground_wait_s"),
    ('foreground_wait_s = "10"', "foreground_wait_s"),
    ("stop_hotkey = 3", "stop_hotkey"),
    ("data_dir = 3", "data_dir"),
])
def test_bad_values_name_the_key(tmp_path, line, key):
    with pytest.raises(ConfigError) as e:
        Config.load(write(tmp_path, f'mode = "observe"\n{line}\n'))
    assert key in str(e.value)


@pytest.mark.parametrize("lines", [
    "tooltip_lines = 5",
    'tooltip_lines = { 魔兽要诀 = "0,-1" }',
    "tooltip_lines = { 魔兽要诀 = [] }",
    'tooltip_lines = { 魔兽要诀 = [0, "x"] }',
])
def test_bad_tooltip_lines_are_an_error(tmp_path, lines):
    with pytest.raises(ConfigError) as e:
        Config.load(write(tmp_path, f'mode = "observe"\n{lines}\n'))
    assert "tooltip_lines" in str(e.value)


@pytest.mark.parametrize("key", ["foreground_wait_s", "settle_s"])
@pytest.mark.parametrize("literal", ["nan", "inf", "-inf"])
def test_non_finite_timeouts_are_an_error(tmp_path, key, literal):
    with pytest.raises(ConfigError) as e:
        Config.load(write(tmp_path, f'mode = "observe"\n{key} = {literal}\n'))
    assert key in str(e.value)


@pytest.mark.parametrize("value", [float("nan"), float("inf"), float("-inf")])
def test_direct_non_finite_timeout_is_refused(value):
    with pytest.raises(ConfigError) as e:
        Config(mode="observe", foreground_wait_s=value)
    assert "foreground_wait_s" in str(e.value)


def test_aim_clicks_true_is_still_accepted_and_ignored(tmp_path):
    # Older config files carry `aim_clicks = true`; aimed clicking is now the only way to click.
    cfg = Config.load(write(tmp_path, 'mode = "observe"' + chr(10) + 'aim_clicks = true' + chr(10)))
    assert cfg.mode == "observe" and not hasattr(cfg, "aim_clicks")


@pytest.mark.parametrize("literal", ["false", "1", '"true"', "0", "2.5"])
def test_anything_but_true_for_aim_clicks_is_refused_because_the_old_scheme_is_gone(tmp_path, literal):
    with pytest.raises(ConfigError) as e:
        Config.load(write(tmp_path, f'mode = "observe"' + chr(10) + f'aim_clicks = {literal}' + chr(10)))
    message = str(e.value)
    assert "aim_clicks" in message and "旧" in message and "删除" in message


def test_config_has_no_aim_clicks_setting_any_more():
    with pytest.raises(TypeError):
        Config(mode="observe", aim_clicks=True)


def test_the_example_config_no_longer_mentions_the_old_switch():
    text = (Path(__file__).resolve().parent.parent / "config.example.toml").read_text(encoding="utf-8")
    assert "aim_clicks" not in text


def test_invalid_toml_is_wrapped_as_config_error(tmp_path):
    with pytest.raises(ConfigError):
        Config.load(write(tmp_path, "mode = observe\n"))


def test_trade_kind_defaults_to_both(tmp_path):
    cfg = Config.load(write(tmp_path, 'mode = "observe"\n'))
    assert cfg.trade_kind == "both"


@pytest.mark.parametrize("kind", ["items", "summons", "both"])
def test_trade_kind_is_loaded(tmp_path, kind):
    cfg = Config.load(write(tmp_path, f'mode = "observe"\ntrade_kind = "{kind}"\n'))
    assert cfg.trade_kind == kind


def test_unknown_trade_kind_is_refused_naming_the_key(tmp_path):
    with pytest.raises(ConfigError) as e:
        Config.load(write(tmp_path, 'mode = "observe"\ntrade_kind = "全部"\n'))
    assert "trade_kind" in str(e.value)


def test_direct_bad_trade_kind_is_refused():
    with pytest.raises(ConfigError) as e:
        Config(mode="observe", trade_kind="summon")
    assert "trade_kind" in str(e.value)


def test_storage_threshold_defaults_to_17_and_accepts_zero():
    assert Config(mode="observe").storage_threshold == 17
    assert Config(mode="observe", storage_threshold=0).storage_threshold == 0


def test_storage_threshold_rejects_negative_and_non_int():
    with pytest.raises(ConfigError):
        Config(mode="observe", storage_threshold=-1)
    with pytest.raises(ConfigError):
        Config(mode="observe", storage_threshold=True)
    with pytest.raises(ConfigError):
        Config(mode="observe", storage_threshold="17")


def test_storage_threshold_is_loaded_and_parsed_strictly(tmp_path):
    assert Config.load(write(tmp_path, 'mode = "observe"\nstorage_threshold = 19\n')).storage_threshold == 19
    assert Config.load(write(tmp_path, 'mode = "observe"\nstorage_threshold = 0\n')).storage_threshold == 0
    with pytest.raises(ConfigError) as e:
        Config.load(write(tmp_path, 'mode = "observe"\nstorage_threshold = -1\n'))
    assert "storage_threshold" in str(e.value)
    with pytest.raises(ConfigError) as e:
        Config.load(write(tmp_path, 'mode = "observe"\nstorage_threshold = "17"\n'))
    assert "storage_threshold" in str(e.value)


def test_server_defaults_to_time():
    assert Config(mode="observe").server == "time"


def test_server_is_loaded_and_validated(tmp_path):
    assert Config.load(write(tmp_path, 'mode = "observe"\nserver = "changwan"\n')).server == "changwan"
    assert Config.load(write(tmp_path, 'mode = "observe"\nserver = "time"\n')).server == "time"
    with pytest.raises(ConfigError) as e:
        Config.load(write(tmp_path, 'mode = "observe"\nserver = "free"\n'))
    assert "server" in str(e.value)


def test_direct_bad_server_is_refused():
    with pytest.raises(ConfigError) as e:
        Config(mode="observe", server="free")
    assert "server" in str(e.value)
    with pytest.raises(ConfigError):
        Config(mode="observe", server=1)


def test_auto_shout_defaults_and_loading(tmp_path):
    default_cfg = Config(mode="observe")
    assert default_cfg.auto_shout is False
    assert default_cfg.shout_interval_s == 30.0
    assert default_cfg.shout_jitter_min_s == 3.0
    assert default_cfg.shout_jitter_max_s == 5.0
    assert default_cfg.shout_text == ""

    loaded = Config.load(write(tmp_path, """\
mode = "observe"
auto_shout = true
shout_interval_s = 25
shout_jitter_min_s = 3
shout_jitter_max_s = 5.5
shout_text = "#Y天台收兽决=====3W"
"""))
    assert loaded.auto_shout is True
    assert loaded.shout_interval_s == 25.0
    assert loaded.shout_jitter_min_s == 3.0
    assert loaded.shout_jitter_max_s == 5.5
    assert loaded.shout_text == "#Y天台收兽决=====3W"


@pytest.mark.parametrize("line,key", [
    ('auto_shout = "yes"', "auto_shout"),
    ("auto_shout = 1", "auto_shout"),
    ("shout_interval_s = 0", "shout_interval_s"),
    ("shout_interval_s = -5", "shout_interval_s"),
    ("shout_interval_s = true", "shout_interval_s"),
    ("shout_jitter_min_s = -1", "shout_jitter_min_s"),
    ("shout_jitter_min_s = 6\nshout_jitter_max_s = 5", "shout_jitter"),
    ("shout_text = 123", "shout_text"),
])
def test_bad_shout_config_values_are_rejected(tmp_path, line, key):
    with pytest.raises(ConfigError) as e:
        Config.load(write(tmp_path, f'mode = "observe"\n{line}\n'))
    assert key in str(e.value)
