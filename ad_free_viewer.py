import os
import sys
import xml.dom.minidom
from bs4 import BeautifulSoup
from PyQt6.QtCore import QUrl, pyqtSignal, QObject
from PyQt6.QtWidgets import (
    QApplication, QMainWindow, QToolBar, QLineEdit,
    QPushButton, QStackedWidget, QPlainTextEdit, QStatusBar
)
from PyQt6.QtWebEngineWidgets import QWebEngineView
from PyQt6.QtWebEngineCore import (
    QWebEngineUrlRequestInterceptor, QWebEngineProfile, QWebEnginePage
)

# Fallback core domains if easylist.txt is not present locally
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


class EasyListParser:
    """Parses standard Adblock/EasyList filter files into network and CSS rules."""
    def __init__(self, filepath="easylist.txt"):
        self.blocked_domains = set(DEFAULT_BLOCKED_DOMAINS)
        self.url_tokens = ["/ads/", "/adserver", "pagead/", "banner_ad"]
        self.cosmetic_selectors = list(DEFAULT_COSMETIC_SELECTORS)
        self.loaded_file = False

        if os.path.exists(filepath):
            self._parse_file(filepath)
            self.loaded_file = True

    def _parse_file(self, filepath):
        extra_selectors = []
        with open(filepath, "r", encoding="utf-8", errors="ignore") as f:
            for raw_line in f:
                line = raw_line.strip()
                # Skip comments, metadata, and exception rules (@@)
                if not line or line.startswith(("!", "[", "@@")):
                    continue

                # Global cosmetic CSS hiding rules (e.g., ##.ad-box)
                if line.startswith("##"):
                    selector = line[2:].strip()
                    if selector and '"' not in selector and "'" not in selector:
                        extra_selectors.append(selector)

                # Domain-anchored network rules (e.g., ||ads.example.com^)
                elif line.startswith("||") and "^" in line:
                    domain_part = line[2:].split("^", 1)[0].split("/", 1)[0].lower()
                    if domain_part and "*" not in domain_part:
                        self.blocked_domains.add(domain_part)

        # Cap extra global selectors to keep DOM MutationObserver fast
        if extra_selectors:
            self.cosmetic_selectors.extend(extra_selectors[:1500])

    def build_cosmetic_js(self):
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


class InterceptorSignals(QObject):
    request_blocked = pyqtSignal(str)


class AdBlockInterceptor(QWebEngineUrlRequestInterceptor):
    def __init__(self, rules: EasyListParser):
        super().__init__()
        self.rules = rules
        self.signals = InterceptorSignals()

    def interceptRequest(self, info):
        url = info.requestUrl().toString().lower()
        host = info.requestUrl().host().lower()

        # Check exact host and parent domains in O(depth) time
        parts = host.split(".")
        for i in range(len(parts) - 1):
            candidate = ".".join(parts[i:])
            if candidate in self.rules.blocked_domains:
                info.block(True)
                self.signals.request_blocked.emit(host)
                return

        if any(token in url for token in self.rules.url_tokens):
            info.block(True)
            self.signals.request_blocked.emit(host)


class CustomWebPage(QWebEnginePage):
    """Keeps target='_blank' links inside the same ad-free viewer."""
    def createWindow(self, _type):
        return self


def format_markup(raw_text: str) -> str:
    """Pretty-prints XML trees or HTML documents with 2-space indentation."""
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
            # Remove blank lines introduced by minidom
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

        # Load EasyList if placed alongside the script/app
        script_dir = os.path.dirname(os.path.abspath(sys.argv[0]))
        easylist_path = os.path.join(script_dir, "easylist.txt")
        self.rules = EasyListParser(easylist_path)
        self.cosmetic_js = self.rules.build_cosmetic_js()
        self.blocked_count = 0

        # Configure browser profile with network interceptor
        self.profile = QWebEngineProfile.defaultProfile()
        self.interceptor = AdBlockInterceptor(self.rules)
        self.profile.setUrlRequestInterceptor(self.interceptor)

        # Rendered web view
        self.web_view = QWebEngineView()
        self.web_page = CustomWebPage(self.profile, self.web_view)
        self.web_view.setPage(self.web_page)

        # Pretty-printed HTML/XML source view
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
        self._connect_signals()

    def _setup_toolbar(self):
        toolbar = QToolBar("Navigation")
        toolbar.setMovable(False)
        self.addToolBar(toolbar)

        self.back_btn = QPushButton("◀")
        self.forward_btn = QPushButton("▶")
        self.reload_btn = QPushButton("↻")

        self.url_bar = QLineEdit()
        self.url_bar.setPlaceholderText("Enter URL (HTML or XML feed) and press Enter...")
        self.url_bar.setStyleSheet("padding: 5px; font-size: 13px;")

        self.go_btn = QPushButton("Load")
        self.toggle_source_btn = QPushButton("View HTML/XML")
        self.toggle_source_btn.setCheckable(True)

        toolbar.addWidget(self.back_btn)
        toolbar.addWidget(self.forward_btn)
        toolbar.addWidget(self.reload_btn)
        toolbar.addWidget(self.url_bar)
        toolbar.addWidget(self.go_btn)
        toolbar.addWidget(self.toggle_source_btn)

    def _setup_statusbar(self):
        self.status_bar = QStatusBar()
        self.setStatusBar(self.status_bar)
        list_status = (
            f"EasyList loaded ({len(self.rules.blocked_domains):,} domains)"
            if self.rules.loaded_file
            else f"Built-in filter active ({len(self.rules.blocked_domains)} core domains)"
        )
        self.status_bar.showMessage(f"{list_status} | Blocked on page: 0")

    def _connect_signals(self):
        self.back_btn.clicked.connect(self.web_view.back)
        self.forward_btn.clicked.connect(self.web_view.forward)
        self.reload_btn.clicked.connect(self.web_view.reload)
        self.url_bar.returnPressed.connect(self.navigate_to_url)
        self.go_btn.clicked.connect(self.navigate_to_url)
        self.toggle_source_btn.toggled.connect(self.toggle_view_mode)

        self.web_view.urlChanged.connect(self.update_url_bar)
        self.web_view.loadStarted.connect(self.on_load_started)
        self.web_view.loadFinished.connect(self.on_page_loaded)
        self.interceptor.signals.request_blocked.connect(self.on_request_blocked)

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