"""Sourced numbers of the greenhouse envelope (stage W3-D). Pure data, no Home Assistant imports.

Every number carries its provenance (CLAUDE.md number rules):

* materials: visible light transmission (0..1) and thermal transmittance U (W/(m2 K)) from manufacturer data sheets or
  standards, with the URL, the measurement basis and an evidence mark;
* infiltration classes: air changes per hour from ANSI/ASAE EP406.4 Table 2 (the mapping of the five qualitative
  classes onto its rows is a developer decision, BACKLOG decision 144);
* constants of EN ISO 13370 / EN ISO 6946 / EN 12831 as used in the maintainer's planning script.

Evidence marks: ``read_original`` (the source was fetched and the number read there), ``search_summary`` (only a search
snippet), ``standard_not_read`` (a standard value as quoted by the maintainer's planning script; the standard text was not
read), ``physics`` (a definition, e.g. an opaque wall transmits no light). Unknown stays ``None``.
"""

from __future__ import annotations

from dataclasses import dataclass

__all__ = [
    "AIR_HEAT_CAPACITY",
    "ALBEDO_DEFAULT",
    "EN12524_TABLE",
    "INSULATION_CONDUCTIVITY_MAX",
    "LAYER_HEAT_CAPACITY",
    "LayerHeatCapacity",
    "FLOOR_PRESETS",
    "FLOOR_PRESET_ALIASES",
    "GROUND_CONDUCTIVITY_UNKNOWN_SOIL",
    "INFILTRATION_CLASSES",
    "MATERIALS",
    "R_SE",
    "R_SI_DOWN",
    "SOLID_WALL",
    "TWIN_WALL_UNKNOWN",
    "WIND_COEFFICIENT",
    "InfiltrationClass",
    "Material",
    "SourcedConstant",
]

READ = "read_original"
SUMMARY = "search_summary"
STANDARD = "standard_not_read"
PHYSICS = "physics"

SUNLITE = "https://www.plastyeshop.sk/img/cms/SUNLITE_En_Technical_Guide_61353-20210511091538805.pdf"
EXOLON_16 = "https://www.zenit.cz/public/media/Plasty/Zenit_Technicky_List_Plasty_Polykarbonat_Komurkovy_Exolon_2-16.pdf"
PLEXIGLAS_SDP16 = "https://www.ws-onlineshop.de/media/wysiwyg/PDFs/stegplatten/datenblatt-plexiglas-resist-aaa-sdp-16-64.pdf"
SCHEUTEN_FLOAT = "https://scheuten.com/fileadmin/documents/scheuten.com/Technische_specificaties/Basisglas/Scheuten_Float_EN_2018-01.pdf"
CALUMEN_IGU = "https://interglas.se/images/varegrupper/termoruder/2_lags_termoruder_datablade.pdf"
GLASSLINES_IGU = "https://cdn.shopify.com/s/files/1/0793/9011/4107/files/Glasslines-Double-Glazing.pdf"
SKYLUX_POLYCLEAR = "https://cdn.shopify.com/s/files/1/0012/0789/4076/files/D_TD_Technische_Daten_Skylux_Polyclear_Mehrschaliges_Polycarbonatplatten.pdf"
MAKROLON_2_10 = "https://kunststoffdiscount24.de/wp-content/uploads/2020/10/Technisches-Datenblatt-Makrolon-multi-UV-2_10-10_5.pdf"
MAKROLON_5X_16 = "https://www.easytec-info.de/PDF/makrolon_multi_uv_5X_16-25_technisches-datenblatt.pdf"
MAKROLON_3_16 = "https://kunststoffdiscount24.de/wp-content/uploads/2017/10/Makrolon-multi-UV-3-16-20-Technische-Daten.pdf"
SEMCO_ESG_H = "https://www.semcoglas.com/fileadmin/Service/BauPVO/BauPVO_ESG-H/esg-h_klar_ce_le.pdf"
GINEGAR_C643 = "https://ginegar.com/default/mwdownloads/download/link/id/5"
ASAE_EP406 = "https://ceac.arizona.edu/sites/default/files/ASAE%20-.pdf"
NGMA_HEAT_LOSS = "https://new.ngma.com/heat-loss/"
ROMERO_2004 = "https://ceac.arizona.edu/sites/default/files/natural_ventilation_literature_review.pdf"
OWNER_PLAN = "private planning documents (layer build-up and U-value script)"

SOLID_WALL = "solid_wall"
TWIN_WALL_UNKNOWN = "twin_wall_unknown"


@dataclass(frozen=True, slots=True)
class Material:
    """A covering material of walls and roof faces."""

    key: str
    kind: str  # glass | twin_wall | film | solid | twin_wall_unknown
    light_transmission: float | None  # 0..1, visible light (basis in tau_basis)
    u_value: float | None  # W/(m2 K)
    product: str
    tau_basis: str = ""
    u_basis: str = ""
    source: str = ""
    evidence: str = ""
    u_source: str = ""  # when U comes from another source than the transmission
    u_evidence: str = ""
    note: str = ""
    #: Stage W3-F3: total solar energy transmittance g (0..1) from the same data sheet, with its label and basis;
    #: ``None`` = the sheet gives none (the light transmission is then used as a labelled approximation).
    g_value: float | None = None
    g_basis: str = ""


def _sunlite(key: str, mm: int, tau: float, u: float, g: float | None, walls: str = "twin wall") -> Material:
    """A Palram SUNLITE row; ``g`` None = the guide's SHGC column has no value for this row (then no g basis either)."""
    return Material(
        key, "twin_wall", tau, u, f"Palram SUNLITE {walls} {mm} mm, clear",
        "ASTM D1003", "not stated in the guide", SUNLITE, READ,
        note="Palram SUNLITE Technical Guide (distributor copy); one series for 4 to 10 mm"
        + ("" if g is not None else "; the guide gives no SHGC for this row, so g stays unknown"),
        g_value=g,
        g_basis="table 'Colors', column 'Clear', 'SHGC' (no standard named for SHGC; the ASTM D-1003 footnote is for %LT)" if g is not None else "",
    )  # fmt: skip

def _skylux(key: str, product: str, tau: float, u: float, stopped: int, row: str) -> Material:
    """A row of the Skylux price list 2023-03 DE, table 'Technische Eigenschaften Polyclear' (g = 1 - the stopped energy)."""
    return Material(
        key, "twin_wall", tau, u, product, "not stated in the table", "not stated in the table", SKYLUX_POLYCLEAR, READ,
        note=f"Skylux price list 2023-03 DE, table 'Technische Eigenschaften Polyclear', row '{row}'",
        g_value=round(1 - stopped / 100, 2), g_basis=f"same row, column 'aufgehaltene Energie (1-g)' {stopped} %: g = {1 - stopped / 100:.2f}",
    )  # fmt: skip


def _makrolon(key: str, product: str, tau: float, u: float, g: float, source: str, row_note: str) -> Material:
    """A Covestro Makrolon multi UV data sheet (clear 1099); the values are labelled 'Richtwerte' (approx.)."""
    return Material(
        key, "twin_wall", tau, u, product, "Lichttransmissionsgrad D65, ca. value (Richtwert)", "EN ISO 10077-2 (Ug), vertical installation",
        source, READ, note=row_note,
        g_value=g, g_basis="'Gesamtenergiedurchlassgrad g', clear 1099, ca. value (Richtwert)",
    )  # fmt: skip


def _glass(key: str, product: str, tau: float, u: float, g: float, source: str, tau_basis: str, u_basis: str, g_basis: str, note: str = "") -> Material:
    return Material(key, "glass", tau, u, product, tau_basis, u_basis, source, READ, note=note, g_value=g, g_basis=g_basis)  # fmt: skip


def _pe_film_double(key: str, product: str, u: float, row: str) -> Material:
    """Double PE film: the U value is a greenhouse overall coefficient (ASAE EP406 Table 1); no sourced light transmission or g."""
    return Material(
        key, "film", None, u, product, "", "greenhouse overall heat loss coefficient (ANSI/ASAE EP406.4 Table 1, '" + row + "')",
        ASAE_EP406, READ,
        note=f"ANSI/ASAE EP406.4 Table 1, row '{row}'; no source gives a light transmission or g for two film layers, "
        "so both stay unknown (the single-film values are not applied to two layers)",
    )  # fmt: skip


MATERIALS: dict[str, Material] = {
    m.key: m
    for m in (
        _sunlite("pc_twin_4", 4, 0.82, 3.8, 0.83),
        _sunlite("pc_twin_6", 6, 0.80, 3.5, 0.82),
        _sunlite("pc_twin_8", 8, 0.80, 3.3, 0.81),
        _sunlite("pc_twin_10", 10, 0.79, 2.9, 0.81),
        Material(
            "pc_twin_16", "twin_wall", 0.77, 2.8, "Exolon multi UV 2/16-30 (2-wall, 16 mm), clear 2099",
            "D65 (tau D65)", "EN ISO 10077-2", EXOLON_16, READ, note="distributor data sheet (Zenit)",
            g_value=0.74, g_basis="table 'Technická data', 'Celkový prostup energie g', clear 2099: 74 % (no standard named)",
        ),
        Material(
            "polyclear_16", "twin_wall", 0.74, 2.2, "Skylux Polyclear 3-wall 2 x UV 16 mm, clear",
            "not stated in the table", "not stated in the table", SKYLUX_POLYCLEAR, READ,
            note="Skylux price list 2023-03 DE, table 'Technische Eigenschaften Polyclear', row 'Polyclear 3-schalig 2 x UV "
            "16 mm, 980 klar: 2,6 kg, 74 %, U 2,2 W/m2K, 1-g 30 %'; the sheet lists Polyclear 16 mm only as 3-wall; the owner "
            "calls his sheet 'Doppelstegplatte' - if the edge shows only two skins, the 2-wall values differ; cross-check: the "
            f"Covestro Makrolon multi UV 3/16-20 data sheet gives the same values (tau 0.74, Ug 2.2, g 0.70), {MAKROLON_3_16}",
            g_value=0.70, g_basis="same row, column 'aufgehaltene Energie (1-g)' 30 %: g = 0.70",
        ),
        _skylux(
            "polyclear_10_4wall", "Skylux Polyclear 4-wall 10 mm, clear (980)", 0.68, 2.5, 35,
            "Polyclear 10 mm 4-schalig 980 klar 1,75 68 % 2,5 35 % ...",
        ),
        _skylux("skylux_top_x5_16", "Skylux TOP X5 16 mm, clear (980)", 0.64, 2.0, 39, "TOP X5 16 mm 980 klar 2,4 64 % 2,0 39 % ..."),
        _skylux("skylux_top_x6_16", "Skylux TOP X6 16 mm, clear (980)", 0.62, 1.9, 39, "TOP X6 16 mm 980 klar 2,5 62 % 1,9 39 % ..."),
        _skylux("skylux_top_x6_25", "Skylux TOP X6 25 mm, clear (1050)", 0.61, 1.5, 39, "TOP X6 25 mm 1050 klar 3,3 61 % 1,5 39 % ..."),
        _skylux("skylux_top_x6_32", "Skylux TOP X6 32 mm, clear (980)", 0.60, 1.4, 39, "TOP X6 32 mm 980 klar 3,7 60 % 1,4 39 % ..."),
        _sunlite("pc_triple_8", 8, 0.76, 3.0, None, walls="triple wall"),
        _sunlite("pc_triple_10", 10, 0.76, 2.7, None, walls="triple wall"),
        _sunlite("pc_triple_16", 16, 0.76, 2.3, 0.77, walls="triple wall"),
        _sunlite("pc_xlite_16", 16, 0.60, 2.1, 0.61, walls="X-Lite"),
        _sunlite("pc_xlite_20", 20, 0.60, 1.85, 0.65, walls="X-Lite"),
        _sunlite("pc_xlite_25", 25, 0.60, 1.7, 0.65, walls="X-Lite"),
        _sunlite("pc_xlite_32", 32, 0.58, 1.6, 0.66, walls="X-Lite"),
        _sunlite("pc_xlite_35", 35, 0.57, 1.5, 0.59, walls="X-Lite"),
        _sunlite("pc_7wall_16", 16, 0.64, 1.75, None, walls="7-wall"),
        _sunlite("pc_7wall_20", 20, 0.62, 1.55, None, walls="7-wall"),
        _sunlite("pc_7wall_25", 25, 0.60, 1.39, None, walls="7-wall"),
        _makrolon(
            "makrolon_2_10", "Covestro Makrolon multi UV 2/10-10.5 (2-wall, 10 mm), clear 1099", 0.80, 3.0, 0.75, MAKROLON_2_10,
            "Covestro data sheet MF 0053 d (Sept 2015, distributor copy), 'Technische Daten (Richtwerte)': Lichttransmissionsgrad D65 "
            "clear 1099 ca. 80 %, Gesamtenergiedurchlassgrad g ca. 75 %, Ug 3,0 W/m2K (vertical installation; 3,3 W/m2K horizontal)",
        ),
        _makrolon(
            "makrolon_5x_16", "Covestro Makrolon multi UV 5X/16-25 (5-wall, 16 mm), clear 1099", 0.70, 2.0, 0.62, MAKROLON_5X_16,
            "Covestro data sheet MF 0295 d (Sept 2015, distributor copy), 'Technische Daten (Richtwerte)': Lichttransmissionsgrad D65 "
            "clear 1099 ca. 70 %, Gesamtenergiedurchlassgrad g ca. 62 %, Ug 2,0 W/m2K (vertical installation; 2,1 W/m2K horizontal)",
        ),
        Material(
            "pmma_twin_16", "twin_wall", 0.86, 2.5, "PLEXIGLAS Resist AAA SDP 16-64, clear 0RS30 NO DROP AAA",
            "D65 (tau D65), guide value", "not stated (k value, guide value)", PLEXIGLAS_SDP16, READ,
            note="Evonik data sheet 234-30 (July 2015); values are labelled 'Richtwerte' (approx.)",
            g_value=0.82, g_basis="'Gesamtenergiedurchlassgrad g', Farblos 0RS30 NO DROP AAA: ca. 82 % (Richtwert)",
        ),
        _glass(
            "float_glass_3", "Scheuten Float 3 mm, clear", 0.91, 5.8, 0.89, SCHEUTEN_FLOAT, "EN 410", "EN 673",
            "'Total energy transmission (g)', 3 mm: 89 % (EN 410)",
            "Scheuten Float data sheet (2018-01), 3 mm column: light transmission 0.91, U 5.8 (EN 673), g 0.89 (EN 410)",
        ),
        Material(
            "float_glass_4", "glass", 0.91, 5.8, "Scheuten Float 4 mm, clear", "EN 410", "EN 673", SCHEUTEN_FLOAT, READ,
            g_value=0.88, g_basis="'Total energy transmission (g)', 4 mm: 88 % (EN 410)",
        ),
        _glass(
            "float_glass_6", "Scheuten Float 6 mm, clear", 0.90, 5.7, 0.87, SCHEUTEN_FLOAT, "EN 410", "EN 673",
            "'Total energy transmission (g)', 6 mm: 87 % (EN 410)",
            "Scheuten Float data sheet (2018-01), 6 mm column: light transmission 0.90, U 5.7 (EN 673), g 0.87 (EN 410)",
        ),
        _glass(
            "toughened_glass_4", "Semco Dur ESG-H heat-soaked toughened safety glass 4 mm, clear (DIN EN 14179-2)", 0.90, 5.8, 0.87,
            SEMCO_ESG_H, "DIN EN 410 ('Lichttransmission vis')", "DIN EN 673 ('Ug-Wert')", "'g-Wert (DIN EN 410)', 4 mm column",
            "Semco data sheet ESG-H klar (CE), 4 mm column: Ug-Wert (DIN EN 673) 5,8; Lichttransmission vis (DIN EN 410) 0,90; "
            "g-Wert (DIN EN 410) 0,87",
        ),
        Material(
            "igu_4_16_4_air", "glass", 0.83, 2.7, "Insulating glass 4 clear + 16 air + 4 clear (uncoated)",
            "not stated", "not stated", GLASSLINES_IGU, READ, note="Glasslines double glazing brochure (2021); it gives a shading coefficient (SC 0.89) but no g value",
        ),
        Material(
            "igu_4_16_4_argon_lowe", "glass", 0.82, 1.12, "SGG CLIMAPLUS 4 (16 argon 90 %) 4 PLANITHERM XN (low-e)",
            "EN 410", "EN 673", CALUMEN_IGU, READ, note="Calumen Live sheets (Saint-Gobain), 2019",
            g_value=0.65, g_basis="'Solar Factor (g)' 65 % (EN 410 (2011-04))",
        ),
        Material(
            "pe_film_single", "film", 0.90, 6.2, "Single-layer clear PE greenhouse film (Ginegar SUNCOVER CLEAR C643, 150 um)",
            "PAR, ASTM D1003", "greenhouse overall heat loss coefficient (ANSI/ASAE EP406.4 Table 1, 'single plastic')",
            GINEGAR_C643, READ, u_source=ASAE_EP406, u_evidence=READ,
            note="transmission is PAR of a 150 um film; no manufacturer gives a U value for film; the sheet gives no g value",
        ),
        _pe_film_double("pe_film_double", "Double-layer PE greenhouse film", 4.0, "Double polyethylene 4.0 0.70"),
        _pe_film_double(
            "pe_film_double_ir", "Double-layer PE greenhouse film, IR inhibited", 2.8, "Double polyethylene, IR inhibited 2.8 0.50",
        ),
        Material(
            TWIN_WALL_UNKNOWN, "twin_wall_unknown", None, None, "Twin-wall sheet, material and thickness unknown",
            note="polycarbonate or acrylic and the thickness are to be checked; until then light and U stay unknown",
        ),
        Material(
            SOLID_WALL, "solid", 0.0, None, "Solid (opaque) wall, own U value", "opaque: no light passes", "own value",
            evidence=PHYSICS, note="the U value of a solid wall must be entered",
        ),
    )
}


@dataclass(frozen=True, slots=True)
class InfiltrationClass:
    """A qualitative tightness class mapped to a sourced air-change range (1/h); ``high`` None = no upper bound."""

    key: str
    low: float
    high: float | None
    source_row: str
    source: str
    evidence: str


INFILTRATION_CLASSES: dict[str, InfiltrationClass] = {
    c.key: c
    for c in (
        InfiltrationClass("very_tight", 0.5, 1.0, "new construction: glass or fiberglass", ASAE_EP406, READ),
        InfiltrationClass("tight", 0.75, 1.5, "new construction: double plastic film", ASAE_EP406, READ),
        InfiltrationClass("average", 1.0, 2.0, "old construction: glass, good maintenance", ASAE_EP406, READ),
        InfiltrationClass("leaky", 2.0, 4.0, "old construction: glass, poor maintenance", ASAE_EP406, READ),
        InfiltrationClass(
            "visible_gaps", 4.0, None, "above the leakiest row (old construction, poor maintenance: up to 4.0)",
            ASAE_EP406, READ,
        ),
    )
}


@dataclass(frozen=True, slots=True)
class SourcedConstant:
    """A constant with unit and provenance."""

    key: str
    value: float | None
    unit: str
    source: str
    evidence: str
    note: str = ""


#: Volumetric heat capacity of air for H_V = 0.34 * n * V (rho * c_p = 1.2 kg/m3 * 1005 J/(kg K) / 3600 s/h).
AIR_HEAT_CAPACITY = SourcedConstant(
    "air_heat_capacity", 0.34, "Wh/(m3 K)", "EN 12831 (ventilation heat loss H_V = 0.34 * V_dot)", STANDARD,
    "physics: rho c_p of air = 1.2 kg/m3 * 1005 J/(kg K) = 0.335 Wh/(m3 K)",
)
#: Internal surface resistance, heat flow downwards, and external surface resistance (EN ISO 6946).
R_SI_DOWN = SourcedConstant("r_si_down", 0.17, "m2 K/W", "EN ISO 6946 (heat flow downwards); maintainer's planning script", STANDARD)
R_SE = SourcedConstant("r_se", 0.04, "m2 K/W", "EN ISO 6946; maintainer's planning script", STANDARD)
#: Thermal conductivity of the ground when the soil is unknown (EN ISO 13370: 2.0 W/(m K)).
GROUND_CONDUCTIVITY_UNKNOWN_SOIL = SourcedConstant(
    "ground_conductivity", 2.0, "W/(m K)", "EN ISO 13370 (soil unknown: 2.0); maintainer's planning script", STANDARD,
)
#: Wind coefficient c of n(v) = n0 + c * v: no sourced value was found (BACKLOG decision 145), so it stays unknown.
WIND_COEFFICIENT = SourcedConstant(
    "wind_coefficient", None, "1/h per m/s", ROMERO_2004, READ,
    "Fernandez et al. (1992, Venlo glasshouse): leakage not affected by wind; Baptista et al. (1999): linear in wind "
    "speed, coefficients not readable; EP406.4 Table 2: high winds raise the rates. Fit c from night cooling.",
)

#: Floor presets (more can follow). Layers bottom to top: (name key, English name, thickness mm, lambda W/(m K) or None,
#: R m2 K/W or None). The name key gives the panel its translated layer name.
#: "very_well_insulated": the example build-up of a real greenhouse (copied from the read-only planning script,
#: never edited there).
FLOOR_PRESETS: dict[str, dict[str, object]] = {
    "very_well_insulated": {
        "origin": "very_well_insulated",
        "source": OWNER_PLAN,
        "layers": (
            ("floor_gravel", "Base / frost-protection layer (compacted gravel)", 300.0, None, None),
            ("floor_xps", "XPS perimeter insulation under the slab", 80.0, 0.035, None),
            ("floor_pe_film", "PE film 0.2 mm (separating layer)", 0.2, None, None),
            ("floor_slab", "Reinforced concrete slab", 150.0, 2.1, None),
            ("floor_eps", "EPS 035 DEO insulation", 30.0, 0.035, None),
            ("floor_staple", "Staple panel EPS DES 040 with grid film (R 0.75)", 30.0, 0.040, None),
            ("floor_screed", "Heated screed CT-C25-F4 with underfloor heating (PE-RT 16x2, VA 50 mm)", 61.0, 1.2, None),
            ("floor_levelling", "Cement levelling compound with DEVImat", 10.0, 1.0, None),
            ("floor_impact", "Impact sound underlay 1.8 mm", 1.8, 0.18, None),
            ("floor_spc", "SPC vinyl 3.8 mm", 3.8, 0.22, None),
        ),
        "heated_layer_index": 6,
        "wall_thickness_m": 0.10,
        "slab_length_m": 4.134,  # outer foundation size from the planning file
        "slab_width_m": 3.144,
        "edge_insulation": "vertical XPS 80 mm at the slab edge (not credited by the simplified method)",
    },
}
#: Old preset keys that are still accepted as input (stored data and service calls).
FLOOR_PRESET_ALIASES: dict[str, str] = {"owner_plan": "very_well_insulated"}


# -- stage W3-F3: heat capacity of the floor layers and the solar-gain constants ----------------------------------------

#: Table values of DIN EN 12524:2000 (whose tables EN ISO 10456:2007 took over) as reproduced in the ``ht`` library
#: (Caleb Bell, ``ht.insulation.building_materials``: density kg/m3, conductivity W/(m K), heat capacity J/(kg K)).
EN12524_TABLE = "https://ht.readthedocs.io/en/latest/_modules/ht/insulation.html"


@dataclass(frozen=True, slots=True)
class LayerHeatCapacity:
    """Density and specific heat of a floor layer for the heat capacity estimate (a table row and how it was chosen)."""

    name_key: str
    density_kg_m3: float
    specific_heat_j_kg_k: float
    table_row: str
    source: str
    evidence: str
    note: str = ""


#: Per preset layer (``FloorLayer.name_key``). Layers without a row are not counted (named in the estimate).
LAYER_HEAT_CAPACITY: dict[str, LayerHeatCapacity] = {
    r.name_key: r
    for r in (
        LayerHeatCapacity(
            "floor_screed", 2000.0, 1000.0, "Concrete, medium density 2000 kg/m^3: (2000, 1.35, 1000)", EN12524_TABLE, STANDARD,
            "approximation: the table has no screed row; cement screed taken as medium-density concrete",
        ),
        LayerHeatCapacity(
            "floor_levelling", 1600.0, 1000.0, "Plasters and renders, cement sand: (1600, 0.8, 1000)", EN12524_TABLE, STANDARD,
            "approximation: cement levelling compound taken as cement-sand render",
        ),
        LayerHeatCapacity(
            "floor_spc", 1390.0, 900.0, "Plastics, Polyvinylchloride (PVC): (1390, 0.17, 900)", EN12524_TABLE, STANDARD,
            "approximation: SPC vinyl is mineral-filled PVC; the PVC row is used",
        ),
    )
}

#: Layers at or below the topmost layer with a conductivity up to this value are insulation and below it the floor
#: does not follow the air (developer default; a common definition of an insulating material is lambda < 0.1 W/(m K)).
INSULATION_CONDUCTIVITY_MAX = SourcedConstant(
    "insulation_conductivity_max", 0.1, "W/(m K)", "developer default", "developer_default",
    "a common definition of an insulating material (lambda below 0.1 W/(m K)); not looked up in a standard",
)
#: Ground reflectance for the reflected part of the plane-of-array irradiance (developer default; Open-Meteo uses 0.2).
ALBEDO_DEFAULT = SourcedConstant(
    "albedo", 0.2, "", "developer default; Open-Meteo transposes with a fixed albedo of 20 %",
    "developer_default", "https://open-meteo.com/en/docs/historical-weather-api (global tilted irradiance)",
)
