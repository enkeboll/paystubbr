from __future__ import annotations

from datetime import date
from typing import Any

import httpx
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.config import get_settings
from app.models.entities import EconomicCpiMonthly, EconomicRegionalRpp, ResidencePeriod

# Bundled BLS CPI-U (All Urban Consumers, US City Average, 1982-84=100) annual/semi-annual anchors
# interpolated cleanly per month on seed, plus live BLS v2 API refresh.
_SEED_CPI_ANCHORS: dict[int, tuple[float, float]] = {
    2015: (233.707, 236.525),
    2016: (236.916, 241.432),
    2017: (242.839, 246.524),
    2018: (247.867, 251.233),
    2019: (251.712, 256.974),
    2020: (257.971, 260.474),
    2021: (261.582, 278.802),
    2022: (281.148, 296.797),
    2023: (299.170, 306.746),
    2024: (308.417, 315.605),
    2025: (317.671, 324.210),
    2026: (325.500, 331.400),
}

# Bundled BEA Regional Price Parities (US National Average = 100.0)
SEED_RPP_METROS: list[tuple[str, str, str, float]] = [
    ("US_AVG", "United States National Average", "US", 100.0),
    ("41860", "San Francisco-Oakland-Berkeley, CA", "CA", 118.2),
    ("41940", "San Jose-Sunnyvale-Santa Clara, CA", "CA", 119.5),
    ("35620", "New York-Newark-Jersey City, NY-NJ-PA", "NY", 114.6),
    ("31080", "Los Angeles-Long Beach-Anaheim, CA", "CA", 113.8),
    ("42660", "Seattle-Tacoma-Bellevue, WA", "WA", 113.0),
    ("14460", "Boston-Cambridge-Newton, MA-NH", "MA", 112.4),
    ("41740", "San Diego-Chula Vista-Carlsbad, CA", "CA", 113.1),
    ("47900", "Washington-Arlington-Alexandria, DC-VA-MD-WV", "DC", 110.8),
    ("33100", "Miami-Fort Lauderdale-Pompano Beach, FL", "FL", 108.3),
    ("19740", "Denver-Aurora-Lakewood, CO", "CO", 106.2),
    ("16980", "Chicago-Naperville-Elgin, IL-IN-WI", "IL", 103.4),
    ("12420", "Austin-Round Rock-Georgetown, TX", "TX", 101.6),
    ("12060", "Atlanta-Sandy Springs-Alpharetta, GA", "GA", 100.8),
    ("19100", "Dallas-Fort Worth-Arlington, TX", "TX", 101.2),
    ("38060", "Phoenix-Mesa-Chandler, AZ", "AZ", 102.5),
    ("37980", "Philadelphia-Camden-Wilmington, PA-NJ-DE-MD", "PA", 102.9),
    ("33460", "Minneapolis-St. Paul-Bloomington, MN-WI", "MN", 101.4),
    ("39580", "Raleigh-Cary, NC", "NC", 98.4),
    ("34980", "Nashville-Davidson-Murfreesboro-Franklin, TN", "TN", 98.9),
    ("41620", "Salt Lake City, UT", "UT", 99.6),
    ("38300", "Pittsburgh, PA", "PA", 93.8),
    ("18140", "Columbus, OH", "OH", 94.7),
    ("26420", "Houston-The Woodlands-Sugar Land, TX", "TX", 97.8),
    ("19820", "Detroit-Warren-Dearborn, MI", "MI", 94.5),
    ("41180", "St. Louis, MO-IL", "MO", 92.6),
]

# Fast 3-digit ZIP prefix -> MSA lookup for automatic address mapping
_ZIP3_TO_MSA: dict[str, tuple[str, str, str]] = {
    "941": ("41860", "San Francisco-Oakland-Berkeley, CA", "CA"),
    "940": ("41860", "San Francisco-Oakland-Berkeley, CA", "CA"),
    "945": ("41860", "San Francisco-Oakland-Berkeley, CA", "CA"),
    "946": ("41860", "San Francisco-Oakland-Berkeley, CA", "CA"),
    "950": ("41940", "San Jose-Sunnyvale-Santa Clara, CA", "CA"),
    "951": ("41940", "San Jose-Sunnyvale-Santa Clara, CA", "CA"),
    "100": ("35620", "New York-Newark-Jersey City, NY-NJ-PA", "NY"),
    "101": ("35620", "New York-Newark-Jersey City, NY-NJ-PA", "NY"),
    "112": ("35620", "New York-Newark-Jersey City, NY-NJ-PA", "NY"),
    "070": ("35620", "New York-Newark-Jersey City, NY-NJ-PA", "NJ"),
    "900": ("31080", "Los Angeles-Long Beach-Anaheim, CA", "CA"),
    "980": ("42660", "Seattle-Tacoma-Bellevue, WA", "WA"),
    "981": ("42660", "Seattle-Tacoma-Bellevue, WA", "WA"),
    "021": ("14460", "Boston-Cambridge-Newton, MA-NH", "MA"),
    "921": ("41740", "San Diego-Chula Vista-Carlsbad, CA", "CA"),
    "200": ("47900", "Washington-Arlington-Alexandria, DC-VA-MD-WV", "DC"),
    "222": ("47900", "Washington-Arlington-Alexandria, DC-VA-MD-WV", "VA"),
    "331": ("33100", "Miami-Fort Lauderdale-Pompano Beach, FL", "FL"),
    "802": ("19740", "Denver-Aurora-Lakewood, CO", "CO"),
    "606": ("16980", "Chicago-Naperville-Elgin, IL-IN-WI", "IL"),
    "787": ("12420", "Austin-Round Rock-Georgetown, TX", "TX"),
    "303": ("12060", "Atlanta-Sandy Springs-Alpharetta, GA", "GA"),
    "752": ("19100", "Dallas-Fort Worth-Arlington, TX", "TX"),
    "850": ("38060", "Phoenix-Mesa-Chandler, AZ", "AZ"),
    "191": ("37980", "Philadelphia-Camden-Wilmington, PA-NJ-DE-MD", "PA"),
    "554": ("33460", "Minneapolis-St. Paul-Bloomington, MN-WI", "MN"),
    "276": ("39580", "Raleigh-Cary, NC", "NC"),
    "372": ("34980", "Nashville-Davidson-Murfreesboro-Franklin, TN", "TN"),
    "841": ("41620", "Salt Lake City, UT", "UT"),
    "152": ("38300", "Pittsburgh, PA", "PA"),
    "432": ("18140", "Columbus, OH", "OH"),
    "770": ("26420", "Houston-The Woodlands-Sugar Land, TX", "TX"),
}


def resolve_msa_for_location(
    postal_code: str | None = None, city: str | None = None, state_code: str | None = None
) -> tuple[str, str]:
    if postal_code and len(postal_code.strip()) >= 3:
        z3 = postal_code.strip()[:3]
        if z3 in _ZIP3_TO_MSA:
            code, name, _ = _ZIP3_TO_MSA[z3]
            return (code, name)
    if city:
        c_low = city.strip().lower()
        for code, name, _, _ in SEED_RPP_METROS:
            if c_low in name.lower():
                return (code, name)
    if state_code:
        for code, name, st, _ in SEED_RPP_METROS:
            if st.upper() == state_code.strip().upper():
                return (code, name)
    return ("US_AVG", "United States National Average")


async def ensure_economic_seed_data(session: AsyncSession) -> None:
    """Idempotently populates CPI-U monthly data and BEA Regional Price Parities on startup."""
    existing_cpi = await session.scalar(select(EconomicCpiMonthly.year_month).limit(1))
    if existing_cpi is None:
        for yr, (jan_val, dec_val) in sorted(_SEED_CPI_ANCHORS.items()):
            for month in range(1, 13):
                frac = (month - 1) / 11.0
                interp = round(jan_val + (dec_val - jan_val) * frac, 3)
                session.add(
                    EconomicCpiMonthly(
                        year_month=f"{yr:04d}-{month:02d}",
                        country_code="US",
                        cpi_u_index=interp,
                    )
                )

    existing_rpp = await session.scalar(select(EconomicRegionalRpp.id).limit(1))
    if existing_rpp is None:
        for msa_code, msa_name, st_code, rpp in SEED_RPP_METROS:
            session.add(
                EconomicRegionalRpp(
                    year=2025,
                    msa_code=msa_code,
                    msa_name=msa_name,
                    state_code=st_code,
                    country_code="US",
                    rpp_all_items=rpp,
                )
            )
    await session.flush()


async def sync_bls_cpi_from_api(session: AsyncSession, start_year: int = 2018) -> int:
    """Pulls official monthly CPI-U (`CUUR0000SA0`) from the BLS Public Data API v2."""
    settings = get_settings()
    end_year = date.today().year
    payload: dict[str, Any] = {
        "seriesid": ["CUUR0000SA0"],
        "startyear": str(start_year),
        "endyear": str(end_year),
    }
    if settings.bls_api_key:
        payload["registrationkey"] = settings.bls_api_key

    upserted = 0
    async with httpx.AsyncClient(timeout=20.0) as client:
        resp = await client.post("https://api.bls.gov/publicAPI/v2/timeseries/data/", json=payload)
        resp.raise_for_status()
        body = resp.json()

    series_list = body.get("Results", {}).get("series", [])
    for series in series_list:
        for row in series.get("data", []):
            period = str(row.get("period", ""))
            if not (period.startswith("M") and "01" <= period[1:] <= "12"):
                continue
            ym = f"{int(row['year']):04d}-{int(period[1:]):02d}"
            val = float(row["value"])
            existing = await session.scalar(
                select(EconomicCpiMonthly).where(
                    EconomicCpiMonthly.year_month == ym,
                    EconomicCpiMonthly.country_code == "US",
                )
            )
            if existing:
                existing.cpi_u_index = val
            else:
                session.add(EconomicCpiMonthly(year_month=ym, country_code="US", cpi_u_index=val))
            upserted += 1

    await session.flush()
    return upserted


class EconomicNormalizer:
    """In-memory fast lookup computed per analytics request."""

    def __init__(
        self,
        cpi_by_ym: dict[str, float],
        rpp_by_msa: dict[str, float],
    ) -> None:
        self.cpi_by_ym = cpi_by_ym
        self.rpp_by_msa = rpp_by_msa
        self.latest_ym = max(cpi_by_ym.keys()) if cpi_by_ym else "2026-12"

    def cpi_for_date(self, d: date) -> float:
        ym = f"{d.year:04d}-{d.month:02d}"
        if ym in self.cpi_by_ym:
            return self.cpi_by_ym[ym]
        if not self.cpi_by_ym:
            return 300.0
        # Clamp to nearest available historical or latest month
        sorted_keys = sorted(self.cpi_by_ym.keys())
        if ym < sorted_keys[0]:
            return self.cpi_by_ym[sorted_keys[0]]
        return self.cpi_by_ym[sorted_keys[-1]]

    def rpp_for_msa(self, msa_code: str | None) -> float:
        if not msa_code:
            return 100.0
        return self.rpp_by_msa.get(msa_code, 100.0)

    @staticmethod
    def resolve_person_msa_on_date(
        residences: list[ResidencePeriod],
        pay_date: date,
        extracted_zip: str | None = None,
        default_msa: str | None = None,
    ) -> str:
        for res in residences:
            if pay_date >= res.effective_from and (res.effective_to is None or pay_date <= res.effective_to):
                return res.msa_code
        if extracted_zip:
            code, _ = resolve_msa_for_location(postal_code=extracted_zip)
            if code != "US_AVG":
                return code
        return default_msa or "US_AVG"

    def multiplier(
        self,
        *,
        pay_date: date,
        source_msa: str | None,
        mode: str,
        target_ym: str | None = None,
        target_msa: str | None = None,
    ) -> float:
        if mode == "NOMINAL":
            return 1.0
        ref_ym = target_ym if (target_ym and target_ym in self.cpi_by_ym) else self.latest_ym
        cpi_target = self.cpi_by_ym.get(ref_ym, 300.0)
        cpi_source = self.cpi_for_date(pay_date)
        mult = (cpi_target / cpi_source) if cpi_source > 0 else 1.0

        if mode == "INFLATION_AND_COL":
            rpp_target = self.rpp_for_msa(target_msa or "US_AVG")
            rpp_source = self.rpp_for_msa(source_msa)
            if rpp_source > 0:
                mult *= rpp_target / rpp_source
        return mult


async def load_economic_normalizer(session: AsyncSession) -> EconomicNormalizer:
    await ensure_economic_seed_data(session)
    cpi_rows = (await session.scalars(select(EconomicCpiMonthly))).all()
    rpp_rows = (await session.scalars(select(EconomicRegionalRpp))).all()
    return EconomicNormalizer(
        cpi_by_ym={r.year_month: r.cpi_u_index for r in cpi_rows},
        rpp_by_msa={r.msa_code: r.rpp_all_items for r in rpp_rows},
    )
