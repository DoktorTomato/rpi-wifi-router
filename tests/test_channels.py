from manager.core.channels import regulatory_channels


def test_ua_2_4_ghz():
    assert regulatory_channels("UA", "2.4") == {n: False for n in range(1, 14)}


def test_ua_5_ghz():
    channels = regulatory_channels("UA", "5")
    assert [n for n, dfs in channels.items() if not dfs] == [36, 40, 44, 48, 149, 153, 157, 161, 165]
    assert [n for n, dfs in channels.items() if dfs] == [52, 56, 60, 64, *range(100, 141, 4)]
    assert 144 not in channels  # reaches past 5725 MHz


def test_unknown_country():
    assert regulatory_channels("XX", "2.4") == {}
