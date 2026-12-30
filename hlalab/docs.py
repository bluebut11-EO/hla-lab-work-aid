"""QC documents: where vendors publish them, fetching them, and checking files before they are kept."""
import hashlib
import html
import re
import urllib.error
import urllib.request
from pathlib import Path
from urllib.parse import quote, unquote, urljoin, urlsplit

from .errors import Invalid
from .i18n import T

MAX_BYTES = 50_000_000
KINDS = {"coa": ("성적서 (CoA)", "Certificate (CoA)"), "insert": ("설명서", "Package insert"), "worksheet": ("워크시트", "Worksheet"),
         "qc": ("QC 기록", "QC record"), "sds": ("안전보건자료 (SDS)", "Safety data sheet"), "other": ("기타", "Other")}

# How each vendor hands out lot documents, seen on its own website on 2026-12-30.
# auto: the address holds the lot number and the page lists the files; web: a person searches or signs in there.
SITES = [
    ("gendx", "GenDx / CareDx: Olerup SSP, QTYPE", "auto", "https://labproducts.gendx.com/lot-search?q={lot}&ProductNo={catalog}&LotNo={lot}",
     "Lot별 설명서, 워크시트, 성적서를 로그인 없이 받을 수 있습니다.", "Inserts, worksheets and certificates per lot, without signing in."),
    ("onelambda", "One Lambda (Thermo Fisher)", "web", "https://forms.onelambda.com/documentdownloads",
     "이메일을 입력한 뒤 제품과 Lot을 고릅니다.", "Enter an email address, then choose the product and lot."),
    ("werfen", "Werfen / Immucor: LIFECODES", "web", "https://transfusionandtransplant.werfen.com/en-us/product/lifecodes-hla-sso-typing-kits/",
     "Customer Center에 고객 계정으로 로그인해야 합니다.", "Needs a customer account for the Customer Center."),
    ("illumina", "Illumina", "web", "https://support.illumina.com/certificates-of-analysis-conformance.html",
     "Lot 번호로 성적서를 찾습니다.", "Search for the certificate by lot number."),
    ("biorad", "Bio-Rad", "web", "https://www.bio-rad.com/en-us/certificate-of-analysis",
     "Catalog #와 Lot #로 성적서를 찾습니다.", "Search by catalog and lot number."),
    ("fisher", "Fisher Scientific", "web", "https://www.fishersci.com/search/documents?type=certificates",
     "Catalog #와 Lot #로 성적서를 찾습니다.", "Search by catalog and lot number."),
    ("qiagen", "QIAGEN", "web", "https://www.qiagen.com/us/knowledge-and-support/product-and-technical-support/quality-and-safety-data/cofa-search",
     "Lot 번호로 성적서를 찾습니다.", "Search for the certificate by lot number."),
]

_ZIP, _OLE = (b"PK\x03\x04",), (b"\xd0\xcf\x11\xe0",)
TYPES = {".pdf": (b"%PDF",), ".docx": _ZIP, ".xlsx": _ZIP, ".doc": _OLE, ".xls": _OLE, ".png": (b"\x89PNG",),
         ".jpg": (b"\xff\xd8",), ".jpeg": (b"\xff\xd8",), ".tif": (b"II", b"MM"), ".tiff": (b"II", b"MM"), ".csv": (), ".txt": ()}



def kind_label(kind):
    return T(*KINDS.get(kind, KINDS["other"]))


def guess_kind(name):
    n = re.sub(r"[_\W]+", " ", name.lower())
    for kind, words in (("sds", r"m?sds|safety data"), ("worksheet", r"work ?sheet"), ("coa", r"c ?of ?a|coa|certificate|doc r\d+"),
                        ("insert", r"pi|ifu|insert|instructions?")):
        if re.search(rf"\b(?:{words})\b", n):
            return kind
    return "other"


def clean_name(name, limit=90):
    """A file name every Windows PC accepts."""
    p = Path(re.sub(r'[<>:"/\\|?*\x00-\x1f]+', " ", name))
    stem, ext = re.sub(r"\s+", " ", p.stem).strip(" ."), p.suffix.lower()
    if re.fullmatch(r"(?i)con|prn|aux|nul|com\d|lpt\d", stem):
        stem += "_"
    return (stem[:limit].strip(" .") or "document") + ext


def check_file(name, data):
    """Only documents and pictures are kept, and only if the content is what the name says."""
    ext = Path(name).suffix.lower()
    if ext not in TYPES:
        raise Invalid(T(f"저장할 수 없는 파일 형식입니다: {ext or name}\nPDF, Word, Excel, 그림, CSV만 됩니다.",
                        f"This file type cannot be kept: {ext or name}\nUse PDF, Word, Excel, pictures or CSV."))
    if not data:
        raise Invalid(T("빈 파일입니다.", "The file is empty."))
    if len(data) > MAX_BYTES:
        raise Invalid(T("파일이 50MB보다 큽니다.", "The file is larger than 50 MB."))
    if (TYPES[ext] and not data.startswith(TYPES[ext])) or (not TYPES[ext] and b"\0" in data[:4096]):
        raise Invalid(T(f"파일 내용이 {ext} 형식이 아닙니다. 로그인 화면이나 오류 화면이 저장된 것일 수 있습니다: {name}",
                        f"The content is not a {ext} file. It may be a saved sign-in or error page: {name}"))


def digest(data):
    return hashlib.sha256(data).hexdigest()


# --- vendor website --------------------------------------------------------
def fill(address, catalog, lot):
    """The vendor's address with this item's numbers in it."""
    for tag, value, name in (("{lot}", lot, "Lot #"), ("{catalog}", catalog, "Catalog #")):
        if tag in address:
            if not value:
                raise Invalid(T(f"{name}가 있어야 찾을 수 있습니다.", f"{name} is needed for the search."))
            address = address.replace(tag, quote(str(value), safe=""))
    check_address(address)
    return address


def check_address(address):
    if urlsplit(address).scheme != "https" or not urlsplit(address).hostname:
        raise Invalid(T("주소는 https:// 로 시작해야 합니다.", "The address must start with https://"))


class _HttpsOnly(urllib.request.HTTPRedirectHandler):
    def redirect_request(self, req, fp, code, msg, headers, newurl):
        check_address(newurl)
        return super().redirect_request(req, fp, code, msg, headers, newurl)


def get(address):
    """(final address, content type, bytes). Uses the proxy and certificates set up in Windows."""
    check_address(address)
    opener = urllib.request.build_opener(_HttpsOnly)
    req = urllib.request.Request(address, headers={"User-Agent": "Mozilla/5.0 (HLA Lab Work Aid)"})
    try:
        with opener.open(req, timeout=25) as r:
            data = r.read(MAX_BYTES + 1)
            return r.geturl(), r.headers.get_content_type(), data
    except urllib.error.HTTPError as e:
        raise Invalid(T(f"벤더 사이트가 요청을 받지 않았습니다 (HTTP {e.code}). '사이트 열기'로 직접 받아 주세요.",
                        f"The vendor's site refused the request (HTTP {e.code}). Use 'Open website' instead.")) from None
    except (OSError, ValueError) as e:
        raise Invalid(T(f"벤더 사이트에 연결하지 못했습니다. 인터넷 연결을 확인하세요.\n{e}",
                        f"Could not reach the vendor's site. Check the internet connection.\n{e}")) from None


def links(page, text, lot):
    """Document links on the page, on the vendor's own site, that name this lot."""
    host, found = urlsplit(page).hostname, {}
    want = re.compile(rf"(?<![0-9a-z]){re.escape(lot)}(?![0-9a-z])", re.I)
    for href in re.findall(r"""<a\b[^>]*?\bhref\s*=\s*["']([^"']+)""", text, re.I):
        url = urljoin(page, html.unescape(href).strip())
        parts = urlsplit(url)
        name = clean_name(unquote(parts.path).rsplit("/", 1)[-1])
        if parts.scheme == "https" and parts.hostname == host and Path(name).suffix in TYPES and want.search(name):
            path = quote(unquote(parts.path), safe="/")
            found.setdefault(f"https://{parts.netloc}{path}" + (f"?{parts.query}" if parts.query else ""), name)
    return [{"url": u, "name": n, "kind": guess_kind(n) if guess_kind(n) != "other" or "/certificates/" not in u else "coa"}
            for u, n in found.items()]


def find(address, lot):
    """Look the lot up on the vendor's site. Returns [{url, name, kind}]."""
    page, kind, data = get(address)
    if kind == "application/pdf":
        return [{"url": page, "name": clean_name(unquote(urlsplit(page).path).rsplit("/", 1)[-1] or "certificate.pdf"), "kind": "coa"}]
    return links(page, data.decode("utf-8", "replace"), lot)


def download(link):
    data = get(link["url"])[2]
    check_file(link["name"], data)
    return data


_VENDOR_WORDS = {"gendx": "gendx|caredx|olerup", "onelambda": "one ?lambda", "werfen": "werfen|immucor|lifecodes", "illumina": "illumina",
                 "biorad": "bio ?rad", "fisher": "fisher|thermo", "qiagen": "qiagen"}


def site_for(vendor, address=None):
    """Where this vendor's lot documents are: the lab's own address first, then the known sites. None if unknown."""
    if address:
        return {"address": address, "note": next((T(s[4], s[5]) for s in SITES if s[3] == address), "")}
    name = re.sub(r"[_\W]+", " ", vendor.lower())
    for key, _, _, url, ko, en in SITES:
        if re.search(rf"\b(?:{_VENDOR_WORDS[key]})", name):
            return {"address": url, "note": T(ko, en)}
    return None
