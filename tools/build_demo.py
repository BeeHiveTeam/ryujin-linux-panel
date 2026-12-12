"""Bundle the real UI with a local simulator and no network capability."""
from pathlib import Path
import re

ROOT = Path(__file__).resolve().parents[1]


def build():
    html = (ROOT / 'index.html').read_text(encoding='utf-8')
    css = (ROOT / 'panel.css').read_text(encoding='utf-8')
    lang = (ROOT / 'i18n.js').read_text(encoding='utf-8')
    demo = (ROOT / 'tools/demo.js').read_text(encoding='utf-8')
    html = html.replace('<link rel="stylesheet" href="/panel.css">', '<style>' + css + '</style>')
    html = html.replace('<script src="/i18n.js"></script>', '<script>' + lang + '\n' + demo + '</script>')
    html = re.sub(r'\bfetch\(', 'demoFetch(', html)
    html = html.replace('ryujin-', 'ryujin-demo-')
    html = html.replace('<head>', '''<head>
  <meta http-equiv="Content-Security-Policy" content="default-src 'none'; script-src 'unsafe-inline'; style-src 'unsafe-inline'; img-src blob: data:; connect-src 'none'; base-uri 'none'; form-action 'none'">''')
    html = html.replace('<body>', '''<body>
  <aside style="padding:.45rem;background:#193630;color:#a6f5db;text-align:center;font-weight:600" id="demo-notice"></aside>''')
    html = html.replace('panelLanguage.preparePage();', '''panelLanguage.preparePage();
document.getElementById("demo-notice").textContent = panelLanguage.language === "ru" ?
  "ДЕМО · Все данные и действия имитируются в браузере" : "DEMO · All readings and controls are simulated in this browser";''')
    if 'src="/' in html or 'href="/' in html or 'demoFetch("/api/' not in html:
        raise ValueError('Unbundled UI')
    out = ROOT / 'dist/ryujin-demo.html'
    out.parent.mkdir(exist_ok=True)
    out.write_text(html, encoding='utf-8', newline='\n')
    return out


if __name__ == '__main__':
    print(build())
