"""M9d: palettes (contrast), logo rules, the Owner's branding screen, and "two farms look
different" (SRS 19.3, FR-BR1..BR4)."""

from __future__ import annotations

import ast
import base64
import json
import re
from pathlib import Path
from typing import Any

import pytest
from django.test import Client

from apps.audit.models import AuditEvent
from apps.farms import branding as b
from apps.farms.context import farm_context
from apps.farms.models import Farm, FarmProfile
from apps.farms.starter import apply_starter_template
from tests.accounts.helpers import A, B, sign_in
from tests.conftest import make_farm, make_member

pytestmark = [
    pytest.mark.django_db(transaction=True),
    pytest.mark.usefixtures("restricted_login"),
]

PNG = b.PNG + b"\x00" * 40
JPEG = b.JPEG + b"\xe0" + b"\x00" * 40


def enc(raw: bytes) -> str:
    return base64.b64encode(raw).decode()


def put(c: Client, host: str, data: Any) -> Any:
    return c.put(
        "/api/branding/", json.dumps(data), content_type="application/json", HTTP_HOST=host
    )


def farm_with_owner(name: str, host: str, currency: str = "") -> tuple[Farm, Client]:
    farm = make_farm(name, host)
    if currency:
        Farm.objects.filter(pk=farm.pk).update(currency_label=currency)
    with farm_context(farm):
        apply_starter_template()
    make_member(farm, "owner1", role="owner")
    return farm, sign_in(host, "owner1")


# --- palettes -----------------------------------------------------------------------------------


def test_there_are_exactly_six_palettes_with_plain_hex_colours() -> None:
    assert list(b.PALETTES) == ["green", "blue", "teal", "clay", "purple", "slate"]
    for key, p in b.PALETTES.items():
        for mode in ("light", "dark"):
            assert set(p[mode]) == {"accent", "on", "strong", "soft"}, key
            assert all(re.fullmatch(r"#[0-9a-f]{6}", v) for v in p[mode].values()), key


def test_contrast_function_is_the_wcag_one() -> None:
    assert round(b.contrast("#000000", "#ffffff"), 2) == 21.0
    assert b.contrast("#777777", "#777777") == 1.0


@pytest.mark.parametrize("key", list(b.PALETTES))
@pytest.mark.parametrize("mode", ["light", "dark"])
def test_every_text_pair_has_at_least_4_5_to_1(key: str, mode: str) -> None:
    t = b.PALETTES[key][mode]
    surface = b.SURFACE[mode]
    assert b.contrast(t["on"], t["accent"]) >= 4.5, "button text on the accent"
    assert b.contrast(t["strong"], surface) >= 4.5, "links and headings on the page"
    assert b.contrast(t["strong"], t["soft"]) >= 4.5, "active menu item on its tint"
    assert b.contrast(t["accent"], surface) >= 3.0, "the accent as a control edge"


def test_the_default_palette_is_green_and_unknown_falls_back() -> None:
    assert b.DEFAULT_PALETTE == "green"
    assert b.palette_tokens("nonsense") == b.palette_tokens("green")


# --- logo rules ---------------------------------------------------------------------------------


def test_logo_accepts_png_and_jpeg_only_within_200_kb() -> None:
    assert b.read_logo(enc(PNG)) == (PNG, "png")
    assert b.read_logo(enc(JPEG)) == (JPEG, "jpeg")
    assert b.read_logo("data:image/png;base64," + enc(PNG))[1] == "png"
    exactly = b.PNG + b"\x00" * (b.LOGO_MAX_BYTES - len(b.PNG))
    assert b.read_logo(enc(exactly))[1] == "png"
    for bad in (
        enc(exactly + b"\x00"),  # one byte over
        enc(b"<svg xmlns='http://www.w3.org/2000/svg'><script>alert(1)</script></svg>"),
        enc(b"GIF89a" + b"\x00" * 20),
        enc(b"%PDF-1.4"),
        enc(b"MZ\x90\x00 an executable"),
        "not base64 !!", "", None, 42,
    ):  # fmt: skip
        with pytest.raises(b.BrandingError):
            b.read_logo(bad)


# --- the Owner's screen -------------------------------------------------------------------------


def test_owner_reads_and_saves_branding_and_it_is_audited() -> None:
    farm, owner = farm_with_owner("Alpha Eggs", A)
    page = owner.get("/api/branding/", HTTP_HOST=A).json()
    assert page["name"] == "Alpha Eggs" and page["palette"] == "green" and page["logo"] is None
    assert [p["key"] for p in page["palettes"]] == list(b.PALETTES)
    r = put(
        owner,
        A,
        {
            "display_name": "Alpha Fresh Eggs",
            "palette": "blue",
            "currency_label": "PKR",
            "logo": enc(PNG),
        },
    )
    assert r.status_code == 200, r.content
    out = r.json()
    assert (out["name"], out["palette"], out["currency_label"]) == (
        "Alpha Fresh Eggs",
        "blue",
        "PKR",
    )
    assert out["logo"].startswith("/api/auth/logo/?v=1") and out["farm_name"] == "Alpha Eggs"
    assert Farm.objects.get(pk=farm.pk).currency_label == "PKR"
    with farm_context(farm):
        ev = AuditEvent.objects.get(action="branding.update")
        assert ev.after["palette"] == "blue" and ev.before["palette"] == "green"
        assert ev.after["logo"] and not ev.before["logo"]
        assert enc(PNG)[:30] not in json.dumps(ev.after)  # a fingerprint, never the picture
    # change the name only: logo stays and version does not move
    again = put(owner, A, {"display_name": ""}).json()
    assert again["name"] == "Alpha Eggs" and again["logo"].endswith("v=1")
    removed = put(owner, A, {"remove_logo": True}).json()
    assert removed["logo"] is None
    assert owner.get("/api/auth/logo/", HTTP_HOST=A).status_code == 404


@pytest.mark.parametrize(
    "bad",
    [
        {"palette": "hotpink"}, {"palette": "#ff00ff"}, {"display_name": "x" * 121},
        {"currency_label": "TOOLONGLABEL"}, {"logo": enc(b"not a picture")},
        {"logo": enc(b.PNG + b"\x00" * (b.LOGO_MAX_BYTES + 5))},
    ],
)  # fmt: skip
def test_bad_branding_is_refused_and_changes_nothing(bad: dict[str, Any]) -> None:
    farm, owner = farm_with_owner("Alpha Eggs", A)
    r = put(owner, A, {"display_name": "Changed", **bad})
    assert r.status_code == 400 and r.json()["detail"]
    with farm_context(farm):
        assert FarmProfile.objects.get().display_name == ""
        assert not AuditEvent.objects.filter(action="branding.update").exists()


def test_only_the_owner_may_change_branding() -> None:
    farm, owner = farm_with_owner("Alpha Eggs", A)
    make_member(farm, "admin1", role="admin")
    admin = sign_in(A, "admin1")
    assert admin.get("/api/branding/", HTTP_HOST=A).status_code == 403
    assert put(admin, A, {"palette": "blue"}).status_code == 403
    assert put(Client(), A, {"palette": "blue"}).status_code in (401, 403)


# --- what the screens receive -------------------------------------------------------------------


def test_sign_in_page_data_logo_and_me_carry_the_farms_own_branding() -> None:
    farm, owner = farm_with_owner("Alpha Eggs", A, currency="PKR")
    put(owner, A, {"display_name": "Alpha Fresh", "palette": "teal", "logo": enc(PNG)})
    public = Client().get("/api/auth/farm/", HTTP_HOST=A).json()
    assert (
        public["name"] == "Alpha Fresh"
        and public["palette"] == "teal"
        and public["currency_label"] == "PKR"
    )
    assert public["tokens"]["light"] == b.PALETTES["teal"]["light"]
    logo = Client().get("/api/auth/logo/", HTTP_HOST=A)
    assert logo.status_code == 200 and logo["Content-Type"] == "image/png" and logo.content == PNG
    assert (
        logo["X-Content-Type-Options"] == "nosniff" and "sandbox" in logo["Content-Security-Policy"]
    )
    me = owner.get("/api/auth/me/", HTTP_HOST=A).json()
    assert me["farm"] == "Alpha Fresh" and me["currency_label"] == "PKR"
    assert me["branding"]["palette"] == "teal" and me["branding"]["logo"] == public["logo"]


def test_reports_print_the_display_name() -> None:
    farm, owner = farm_with_owner("Alpha Eggs", A)
    put(owner, A, {"display_name": "Alpha Fresh"})
    out = owner.get("/api/reports/trial-balance/", HTTP_HOST=A).json()
    assert out["farm"] == "Alpha Fresh"


def test_two_farms_look_different_and_never_show_each_others() -> None:
    """M9 acceptance: different name, logo, palette and currency label, each its own."""
    farm_a, owner_a = farm_with_owner("Alpha Eggs", A, currency="PKR")
    farm_b, owner_b = farm_with_owner("Bravo Farm", B, currency="USD")
    put(owner_a, A, {"display_name": "Alpha Fresh", "palette": "blue", "logo": enc(PNG)})
    put(owner_b, B, {"display_name": "Bravo Brown", "palette": "clay", "logo": enc(JPEG)})
    seen = {}
    for host, client in ((A, owner_a), (B, owner_b)):
        pub = Client().get("/api/auth/farm/", HTTP_HOST=host).json()
        me = client.get("/api/auth/me/", HTTP_HOST=host).json()
        rep = client.get("/api/reports/trial-balance/", HTTP_HOST=host).json()
        logo = Client().get("/api/auth/logo/", HTTP_HOST=host)
        seen[host] = (pub, me, rep["farm"], logo.content, logo["Content-Type"])
    (pa, ma, ra, la, ta), (pb, mb, rb, lb, tb) = seen[A], seen[B]
    assert (pa["name"], ma["farm"], ra) == ("Alpha Fresh",) * 3
    assert (pb["name"], mb["farm"], rb) == ("Bravo Brown",) * 3
    assert pa["palette"] != pb["palette"] and pa["tokens"] != pb["tokens"]
    assert (pa["currency_label"], pb["currency_label"]) == ("PKR", "USD")
    assert (la, ta) == (PNG, "image/png") and (lb, tb) == (JPEG, "image/jpeg")
    text_a = json.dumps([pa, ma, ra])
    text_b = json.dumps([pb, mb, rb])
    for word in ("Bravo", "USD", "clay"):
        assert word not in text_a, word
    for word in ("Alpha", "PKR", "blue"):
        assert word not in text_b, word


def test_a_logo_is_only_ever_served_to_its_own_farm() -> None:
    farm_a, owner_a = farm_with_owner("Alpha Eggs", A)
    farm_b, _ = farm_with_owner("Bravo Farm", B)
    put(owner_a, A, {"logo": enc(PNG)})
    assert Client().get("/api/auth/logo/", HTTP_HOST=A).status_code == 200
    assert Client().get("/api/auth/logo/", HTTP_HOST=B).status_code == 404


def test_a_new_farm_starts_with_its_own_name_green_and_no_logo() -> None:
    from apps.onboarding.provisioning import provision_farm

    made = provision_farm(
        name="Fresh Farm", address="freshfarm", owner_username="boss1", currency_label="EUR"
    )
    pub = Client().get("/api/auth/farm/", HTTP_HOST=made.host).json()
    assert (pub["name"], pub["palette"], pub["logo"], pub["currency_label"]) == (
        "Fresh Farm",
        "green",
        None,
        "EUR",
    )


# --- FR-BR3 / FR-BR4: nothing hard-coded, no platform words on farm screens ---------------------

ROOT = Path(__file__).resolve().parents[3]
FORBIDDEN_WORDS = re.compile(
    r"tenant|multi-?farm|farmledger|farm ledger|poultry farm manager", re.I
)
HARD_CODED = re.compile(r"\b(PKR|USD|EUR|GBP|INR|AED)\b|Demo Farm|Green Valley|Rs\.? ?\d")


def _strings(path: Path) -> list[str]:
    tree = ast.parse(path.read_text(encoding="utf-8"))
    docstrings = {
        id(n.body[0].value)
        for n in ast.walk(tree)
        if isinstance(n, (ast.Module, ast.ClassDef, ast.FunctionDef, ast.AsyncFunctionDef))
        and n.body
        and isinstance(n.body[0], ast.Expr)
        and isinstance(n.body[0].value, ast.Constant)
    }
    return [
        n.value
        for n in ast.walk(tree)
        if isinstance(n, ast.Constant) and isinstance(n.value, str) and id(n) not in docstrings
    ]


def _farm_facing_python() -> list[Path]:
    skip = {"console", "onboarding", "operator", "subscriptions"}  # operator-side or billing admin
    out = []
    for p in (ROOT / "backend" / "apps").rglob("*.py"):
        rel = p.relative_to(ROOT / "backend" / "apps").parts
        if rel[0] in skip or "migrations" in rel or "management" in rel or p.name == "admin.py":
            continue
        out.append(p)
    return out


def test_no_platform_words_in_texts_a_farm_can_see() -> None:
    hits = []
    for p in _farm_facing_python():
        for s in _strings(p):
            if " " in s.strip() and FORBIDDEN_WORDS.search(s):  # sentences, not internal keys
                hits.append(f"{p.name}: {s[:60]}")
    assert not hits, hits


def _frontend_files() -> list[Path]:
    src = ROOT / "frontend" / "src"
    files = [ROOT / "frontend" / "index.html"]
    for p in src.rglob("*"):
        if (
            p.suffix in {".ts", ".tsx", ".css"}
            and "console" not in p.parts
            and ".test." not in p.name
        ):
            files.append(p)
    return files


def test_no_platform_words_on_farm_screens() -> None:
    hits = [
        f"{p.name}: {m.group(0)}"
        for p in _frontend_files()
        if p.name != "registry.ts"  # the in-app requirements list is a developer page
        for m in [FORBIDDEN_WORDS.search(p.read_text(encoding="utf-8"))]
        if m
    ]
    assert not hits, hits


def test_no_farm_name_logo_or_currency_is_hard_coded() -> None:
    hits = []
    for p in _farm_facing_python():
        for s in _strings(p):
            if HARD_CODED.search(s):
                hits.append(f"{p.name}: {s[:60]}")
    for p in _frontend_files():
        if p.suffix == ".css":
            continue
        if m := HARD_CODED.search(p.read_text(encoding="utf-8")):
            hits.append(f"{p.name}: {m.group(0)}")
    for name in (".env.example", "docker-compose.yml", "Dockerfile", "README.md"):
        for p in list((ROOT / "backend").glob(name)) + list(ROOT.glob(name)):
            if m := HARD_CODED.search(p.read_text(encoding="utf-8")):
                hits.append(f"{p.name}: {m.group(0)}")
    assert not hits, hits
