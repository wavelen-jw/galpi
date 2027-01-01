from tests.galpi.test_live_proxy import proxy, panel_host, site, browsers, enter


def test_channel_affinity(proxy, panel_host, monkeypatch):
    post, peer = proxy
    channel = enter(proxy)
    assert post("poll", channel, 1).status_code == 204
    n = len(peer.requests)
    with monkeypatch.context() as m:
        m.setattr(panel_host.link, "channels", {})
        assert post("poll", channel, 2).status_code == 410
        assert len(peer.requests) == n
    assert post("poll", channel, 2).status_code == 204
    assert post("close", channel).status_code == 204
