from pathlib import Path


def test_quotex_window_is_not_opened_automatically_after_server_connect():
    source = Path("app/src/main/assets/index.html").read_text(encoding="utf-8")
    connect_start = source.index("window.connectServer = async function")
    connect_end = source.index("window.disconnectServer = function", connect_start)
    connect_block = source[connect_start:connect_end]
    assert "openPlatformInsideBotWindow();" not in connect_block


def test_fullscreen_button_offers_return_to_bot_and_restores_300px_window():
    source = Path("app/src/main/assets/index.html").read_text(encoding="utf-8")
    assert "العودة إلى البوت" in source
    assert "h-[300px]" in source
    assert "platScheduleReport();" in source
