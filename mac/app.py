"""Desktop entry point: the same app in its own window."""
import sys
import time

from ptzcolor import server


def self_test():
    """Used by the build: a real calibration against the simulated camera, inside the packaged app."""
    app, _, _ = server.start()
    app.connect({"demo": True, "chart": "new"})
    d = app.detect({"chart": "new"})
    assert d["found"], "chart not found"
    app.calibrate({"chart": "new", "mode": "wb", "bars": True, "quad": d["quad"]})
    while app.job["running"]:
        time.sleep(.2)
    r = app.job["result"]
    assert r, app.job["error"]
    assert max(map(abs, r["after"]["cast"])) < 2, r["after"]["cast"]
    print("self test ok: cast", r["before"]["cast"], "->", r["after"]["cast"])


def update_test(feed):
    """Used by the build: update this very copy from a local stand-in for GitHub."""
    from ptzcolor.updater import Updater
    u = Updater(api=feed + "/latest.json", prefix=feed + "/")
    u.check()
    assert u.state["status"] == "available", u.state
    assert u.install(reopen=False), u.state
    print("update staged:", u.state["version"], "->", u.state["latest"], flush=True)


def main():
    if "--update-test" in sys.argv:
        return update_test(sys.argv[sys.argv.index("--update-test") + 1])
    if "--self-test" in sys.argv:
        return self_test()
    import webview
    app, _, url = server.start()
    webview.settings["ALLOW_DOWNLOADS"] = True
    if "--window-test" not in sys.argv:
        app.updater.watch()
    win = webview.create_window("PTZ Color Match", url, width=1320, height=900, min_size=(720, 560),
                                background_color="#262626")
    app.updater.quit = win.destroy
    outcome = []

    def closing():
        server.finish(app)                                     # never leave a camera half adjusted

    def window_test():
        """Used by the build: does the page load in the window, and does the demo connect?"""
        try:
            win.evaluate_js("document.getElementById('demo').click()")
            for _ in range(60):
                time.sleep(.5)
                if win.evaluate_js("!document.getElementById('cal').disabled && document.getElementById('img').naturalWidth > 0"):
                    outcome.append(True)
                    break
        finally:
            print("window test", "ok" if outcome else "FAILED", flush=True)
            win.destroy()

    win.events.closing += closing
    testing = "--window-test" in sys.argv
    if testing:
        done = []

        def loaded():
            if not done:
                done.append(1)
                import threading
                threading.Thread(target=window_test).start()
        win.events.loaded += loaded
    webview.start(private_mode=False)
    server.finish(app)
    if testing and not outcome:
        sys.exit(1)


if __name__ == "__main__":
    main()
