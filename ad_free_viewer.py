import os
import shutil
import sys
import urllib.request
import xml.dom.minidom
from bs4 import BeautifulSoup
from PyQt6.QtCore import QUrl, pyqtSignal, QObject, QThread, Qt
from PyQt6.QtGui import QKeySequence, QShortcut
from PyQt6.QtWidgets import (
    QApplication, QMainWindow, QToolBar, QLineEdit,
    QPushButton, QStackedWidget, QPlainTextEdit, QStatusBar
)
from PyQt6.QtWebEngineWidgets import QWebEngineView
from PyQt6.QtWebEngineCore import (
    QWebEngineUrlRequestInterceptor, QWebEngineProfile, QWebEnginePage
)

EASYLIST_URL = "https://easylist.to/easylist/easylist.txt"

DEFAULT_BLOCKED_DOMAINS = {
    "doubleclick.net", "googlesyndication.com", "googleadservices.com",
    "adnxs.com", "adsrvr.org", "criteo.com", "taboola.com", "outbrain.com",
    "pubmatic.com", "rubiconproject.com", "openx.net", "amazon-adsystem.com",
    "scorecardresearch.com", "zedo.com", "yieldmo.com", "sharethrough.com",
    "advertising.com", "bidswitch.net", "casalemedia.com", "contextweb.com",
    "exponential.com", "media.net", "moatads.com", "quantserve.com"
}

DEFAULT_COSMETIC_SELECTORS = [
    '[id*="google_ads"]', '[class*="google-ads"]',
    '[id*="ad-container"]', '[class*="ad-container"]',
    '[id*="ad_banner"]', '[class*="ad-banner"]',
    '[class*="sponsored"]', '[data-ad-slot]',
    'ins.adsbygoogle', 'iframe[src*="doubleclick"]',
    'iframe[src*="googlesyndication"]', 'div[aria-label="Advertisement"]'
]


def get_bundled_resource(relative_path: str) -> str:
    base_path = getattr(sys, "_MEIPASS", os.path.dirname(os.path.abspath(__file__)))
    return os.path.join(base_path, relative_path)


def get_user_easylist_path() -> str:
    support_dir = os.path.expanduser("~/Library/Application Support/AdFreeViewer")
    os.makedirs(support_dir, exist_ok=True)
    return os.path.join(support_dir, "easylist.txt")


def resolve_easylist_path() -> str:
    user_file = get_user_easylist_path()
    if os.path.exists(user_file):
        return user_file
    return get_bundled_resource("easylist.txt")


class EasyListParser:
    def __init__(self, filepath: str):
        self.blocked_domains = set(DEFAULT_BLOCKED_DOMAINS)
        self.url_tokens = ["/ads/", "/adserver", "pagead/", "banner_ad"]
        self.cosmetic_selectors = list(DEFAULT_COSMETIC_SELECTORS)
        self.loaded_file = False

        if os.path.exists(filepath):
            self._parse_file(filepath)
            self.loaded_file = True

    def _parse_file(self, filepath: str):
        extra_selectors = []
        with open(filepath, "r", encoding="utf-8", errors="ignore") as f:
            for raw_line in f:
                line = raw_line.strip()
                if not line or line.startswith(("!", "[", "@@")):
                    continue
                if line.startswith("##"):
                    selector = line[2:].strip()
                    if selector and '"' not in selector and "'" not in selector:
                        extra_selectors.append(selector)
                elif line.startswith("||") and "^" in line:
                    domain_part = line[2:].split("^", 1)[0].split("/", 1)[0].lower()
                    if domain_part and "*" not in domain_part:
                        self.blocked_domains.add(domain_part)

        if extra_selectors:
            self.cosmetic_selectors.extend(extra_selectors[:1500])

    def build_cosmetic_js(self) -> str:
        selectors_js = ",".join(f'"{s}"' for s in self.cosmetic_selectors)
        return f"""
        (function() {{
            const adSelectors = [{selectors_js}];
            function purgeAds() {{
                for (let i = 0; i < adSelectors.length; i++) {{
                    try {{
                        document.querySelectorAll(adSelectors[i]).forEach(el => {{
                            el.style.setProperty('display', 'none', 'important');
                            el.remove();
                        }});
                    }} catch (e) {{}}
                }}
            }}
            purgeAds();
            if (document.body && !window.__adObserverAttached) {{
                window.__adObserverAttached = true;
                const observer = new MutationObserver(purgeAds);
                observer.observe(document.body, {{ childList: true, subtree: true }});
            }}
        }})();
        """


class EasyListUpdaterThread(QThread):
    finished_ok = pyqtSignal(object)
    failed = pyqtSignal(str)

    def run(self):
        dest_path = get_user_easylist_path()
        tmp_path = dest_path + ".tmp"
        try:
            req = urllib.request.Request(
                EASYLIST_URL,
                headers={"User-Agent": "Mozilla/5.0 (Macintosh; Intel Mac OS X 10_15_7)"}
            )
            with urllib.request.urlopen(req, timeout=20) as resp, open(tmp_path, "wb") as out:
                shutil.copyfileobj(resp, out)

            shutil.move(tmp_path, dest_path)
            new_rules = EasyListParser(dest_path)
            self.finished_ok.emit(new_rules)
        except Exception as exc:
            if os.path.exists(tmp_path):
                os.remove(tmp_path)
            self.failed.emit(str(exc))


class InterceptorSignals(QObject):
    request_blocked = pyqtSignal(str)


class AdBlockInterceptor(QWebEngineUrlRequestInterceptor):
    def __init__(self, rules: EasyListParser):
        super().__init__()
        self.rules = rules
        self.signals = InterceptorSignals()

    def interceptRequest(self, info):
        rules = self.rules
        url = info.requestUrl().toString().lower()
        host = info.requestUrl().host().lower()

        parts = host.split(".")
        for i in range(len(parts) - 1):
            candidate = ".".join(parts[i:])
            if candidate in rules.blocked_domains:
                info.block(True)
                self.signals.request_blocked.emit(host)
                return

        if any(token in url for token in rules.url_tokens):
            info.block(True)
            self.signals.request_blocked.emit(host)


class CustomWebPage(QWebEnginePage):
    def createWindow(self, _type):
        return self


def format_markup(raw_text: str) -> str:
    stripped = raw_text.lstrip()
    is_xml = (
        stripped.startswith("<?xml")
        or stripped.startswith("<rss")
        or stripped.startswith("<feed")
        or stripped.startswith("<urlset")
    )

    if is_xml:
        try:
            dom = xml.dom.minidom.parseString(raw_text.encode("utf-8"))
            pretty = dom.toprettyxml(indent="  ")
            return "\n".join(line for line in pretty.splitlines() if line.strip())
        except Exception:
            soup = BeautifulSoup(raw_text, "xml")
            return soup.prettify()

    soup = BeautifulSoup(raw_text, "lxml")
    return soup.prettify()


class AdFreeViewer(QMainWindow):
    def __init__(self):
        super().__init__()
        self.setWindowTitle("Ad-Free HTML/XML Viewer")
        self.resize(1280, 840)

        self.rules = EasyListParser(resolve_easylist_path())
        self.cosmetic_js = self.rules.build_cosmetic_js()
        self.blocked_count = 0
        self.updater_thread = None

        self.profile = QWebEngineProfile.defaultProfile()
        self.interceptor = AdBlockInterceptor(self.rules)
        self.profile.setUrlRequestInterceptor(self.interceptor)

        self.web_view = QWebEngineView()
        self.web_page = CustomWebPage(self.profile, self.web_view)
        self.web_view.setPage(self.web_page)

        self.source_view = QPlainTextEdit()
        self.source_view.setReadOnly(True)
        self.source_view.setStyleSheet(
            "font-family: 'Menlo', 'Monaco', monospace; font-size: 13px; "
            "background: #1e1e1e; color: #d4d4d4;"
        )

        self.stack = QStackedWidget()
        self.stack.addWidget(self.web_view)
        self.stack.addWidget(self.source_view)
        self.setCentralWidget(self.stack)

        self._setup_toolbar()
        self._setup_statusbar()
        self._setup_shortcuts()
        self._connect_signals()

    def _setup_toolbar(self):
        toolbar = QToolBar("Navigation")
        toolbar.setMovable(False)
        self.addToolBar(toolbar)

        self.back_btn = QPushButton("◀")
        self.back_btn.setToolTip("Back (⌘←)")
        self.forward_btn = QPushButton("▶")
        self.forward_btn.setToolTip("Forward (⌘→)")
        self.reload_btn = QPushButton("↻")
        self.reload_btn.setToolTip("Reload (⌘R)")

        self.url_bar = QLineEdit()
        self.url_bar.setPlaceholderText("Enter URL (HTML or XML feed) and press Enter...")
        self.url_bar.setStyleSheet("padding: 5px; font-size: 13px;")

        self.go_btn = QPushButton("Load")
        self.toggle_source_btn = QPushButton("View HTML/XML")
        self.toggle_source_btn.setCheckable(True)
        self.update_filters_btn = QPushButton("Update Filters")

        toolbar.addWidget(self.back_btn)
        toolbar.addWidget(self.forward_btn)
        toolbar.addWidget(self.reload_btn)
        toolbar.addWidget(self.url_bar)
        toolbar.addWidget(self.go_btn)
        toolbar.addWidget(self.toggle_source_btn)
        toolbar.addWidget(self.update_filters_btn)

    def _setup_statusbar(self):
        self.status_bar = QStatusBar()
        self.setStatusBar(self.status_bar)
        self._update_status_text()

    def _setup_shortcuts(self):
        # On macOS, Qt maps "Ctrl" to the Command (⌘) key
        self.shortcut_back = QShortcut(QKeySequence("Ctrl+Left"), self)
        self.shortcut_back.setContext(Qt.ShortcutContext.WindowShortcut)
        self.shortcut_back.activated.connect(self._handle_back_shortcut)

        self.shortcut_forward = QShortcut(QKeySequence("Ctrl+Right"), self)
        self.shortcut_forward.setContext(Qt.ShortcutContext.WindowShortcut)
        self.shortcut_forward.activated.connect(self._handle_forward_shortcut)

        # Standard macOS browser conveniences: ⌘R to reload, ⌘L to focus URL bar
        self.shortcut_reload = QShortcut(QKeySequence("Ctrl+R"), self)
        self.shortcut_reload.activated.connect(self.web_view.reload)

        self.shortcut_focus_url = QShortcut(QKeySequence("Ctrl+L"), self)
        self.shortcut_focus_url.activated.connect(self._focus_url_bar)

    def _handle_back_shortcut(self):
        if self.url_bar.hasFocus():
            self.url_bar.home(False)
        else:
            self.web_view.back()

    def _handle_forward_shortcut(self):
        if self.url_bar.hasFocus():
            self.url_bar.end(False)
        else:
            self.web_view.forward()

    def _focus_url_bar(self):
        self.url_bar.setFocus()
        self.url_bar.selectAll()

    def _connect_signals(self):
        self.back_btn.clicked.connect(self.web_view.back)
        self.forward_btn.clicked.connect(self.web_view.forward)
        self.reload_btn.clicked.connect(self.web_view.reload)
        self.url_bar.returnPressed.connect(self.navigate_to_url)
        self.go_btn.clicked.connect(self.navigate_to_url)
        self.toggle_source_btn.toggled.connect(self.toggle_view_mode)
        self.update_filters_btn.clicked.connect(self.start_easylist_update)

        self.web_view.urlChanged.connect(self.update_url_bar)
        self.web_view.loadStarted.connect(self.on_load_started)
        self.web_view.loadFinished.connect(self.on_page_loaded)
        self.interceptor.signals.request_blocked.connect(self.on_request_blocked)

    def start_easylist_update(self):
        if self.updater_thread and self.updater_thread.isRunning():
            return
        self.update_filters_btn.setEnabled(False)
        self.update_filters_btn.setText("Updating...")
        self.status_bar.showMessage("Downloading latest easylist.txt...")

        self.updater_thread = EasyListUpdaterThread()
        self.updater_thread.finished_ok.connect(self.on_easylist_updated)
        self.updater_thread.failed.connect(self.on_easylist_update_failed)
        self.updater_thread.start()

    def on_easylist_updated(self, new_rules: EasyListParser):
        self.rules = new_rules
        self.interceptor.rules = new_rules
        self.cosmetic_js = new_rules.build_cosmetic_js()

        self.update_filters_btn.setEnabled(True)
        self.update_filters_btn.setText("Update Filters")
        self._update_status_text()

        if not self.web_view.url().isEmpty():
            self.web_view.reload()

    def on_easylist_update_failed(self, error_msg: str):
        self.update_filters_btn.setEnabled(True)
        self.update_filters_btn.setText("Update Filters")
        self.status_bar.showMessage(f"EasyList update failed: {error_msg}")

    def navigate_to_url(self):
        raw_text = self.url_bar.text().strip()
        if not raw_text:
            return
        if not raw_text.startswith(("http://", "https://", "file://")):
            raw_text = "https://" + raw_text
        self.web_view.setUrl(QUrl(raw_text))

    def update_url_bar(self, qurl):
        self.url_bar.setText(qurl.toString())

    def on_load_started(self):
        self.blocked_count = 0
        self._update_status_text()

    def on_request_blocked(self, _host):
        self.blocked_count += 1
        self._update_status_text()

    def _update_status_text(self):
        list_status = (
            f"EasyList ({len(self.rules.blocked_domains):,} domains)"
            if self.rules.loaded_file
            else "Built-in filter"
        )
        self.status_bar.showMessage(f"{list_status} | Blocked on page: {self.blocked_count}")

    def on_page_loaded(self, ok):
        if not ok:
            return
        self.web_page.runJavaScript(self.cosmetic_js)
        if self.toggle_source_btn.isChecked():
            self.refresh_source_view()

    def toggle_view_mode(self, checked):
        if checked:
            self.toggle_source_btn.setText("View Rendered")
            self.refresh_source_view()
            self.stack.setCurrentWidget(self.source_view)
        else:
            self.toggle_source_btn.setText("View HTML/XML")
            self.stack.setCurrentWidget(self.web_view)

    def refresh_source_view(self):
        self.web_page.toHtml(lambda raw: self.source_view.setPlainText(format_markup(raw)))


if __name__ == "__main__":
    app = QApplication(sys.argv)
    viewer = AdFreeViewer()
    viewer.show()
    sys.exit(app.exec())