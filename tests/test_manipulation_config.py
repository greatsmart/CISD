import pytest

from quant_research import Config, build_parser


def test_manipulation_bounds_default_to_current_ea_baseline():
    cfg = Config()
    assert cfg.manipulation_min_bars == 1
    assert cfg.manipulation_max_bars == 3


def test_manipulation_max_is_configurable_for_controlled_experiment():
    args = build_parser().parse_args([
        "--manipulation-min-bars", "1",
        "--manipulation-max-bars", "5",
    ])
    cfg = Config(
        manipulation_min_bars=args.manipulation_min_bars,
        manipulation_max_bars=args.manipulation_max_bars,
    )
    assert cfg.manipulation_min_bars == 1
    assert cfg.manipulation_max_bars == 5


@pytest.mark.parametrize(
    "minimum,maximum",
    [(0, 3), (1, 0), (3, 2)],
)
def test_invalid_manipulation_bounds_fail_closed(minimum, maximum):
    with pytest.raises(ValueError):
        Config(
            manipulation_min_bars=minimum,
            manipulation_max_bars=maximum,
        )
