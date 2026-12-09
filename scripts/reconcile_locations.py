"""Re-normalise rétroactivement core.locations avec le GeoResolver SOLID courant."""

from __future__ import annotations

import argparse
import hashlib
import psycopg

from telegram_data.settings import Settings
from telegram_data.validation import load_geo_reference, normalize_event_location


def make_location_key(res) -> str:
    payload = "|".join([
        res.country or "",
        res.region or "",
        res.department or "",
        res.city or "",
        res.district or "",
        res.neighborhood or "",
        res.locality or "",
        res.location_precision,
        res.geo_ref_version,
        "" if res.latitude is None else f"{res.latitude:.6f}",
        "" if res.longitude is None else f"{res.longitude:.6f}",
    ])
    return hashlib.sha256(payload.encode("utf-8")).hexdigest()


def reconcile_locations(*, apply: bool = False) -> dict[str, int]:
    settings = Settings.from_env()
    ref = load_geo_reference()
    checked = 0
    changed_rows = 0
    events_updated = 0

    with psycopg.connect(settings.database_url) as conn:
        with conn.cursor() as cur:
            cur.execute("""
                SELECT DISTINCT l.location_id, l.country, l.region, l.department, l.city,
                       l.district, l.neighborhood, l.locality, l.location_precision,
                       l.latitude, l.longitude
                FROM core.locations l
                JOIN core.events e ON e.location_id = l.location_id
                WHERE e.status = 'ACTIVE'
            """)
            rows = cur.fetchall()
            checked = len(rows)

            for (
                loc_id, country, region, dept, city, district, neighborhood,
                locality, precision, lat, lon,
            ) in rows:
                res = normalize_event_location({
                    "country_raw": country,
                    "region_raw": region,
                    "city_raw": city,
                    "district_raw": district or dept,
                    "neighborhood_raw": neighborhood,
                    "locality_raw": locality,
                }, geo_ref=ref)

                same = (
                    res.country == country
                    and res.region == region
                    and res.department == dept
                    and res.city == city
                    and res.neighborhood == neighborhood
                    and res.locality == locality
                    and res.location_precision == precision
                )
                if same:
                    continue
                changed_rows += 1
                if not apply:
                    continue

                new_key = make_location_key(res)
                cur.execute("SELECT location_id FROM core.locations WHERE location_key = %s", (new_key,))
                existing = cur.fetchone()
                if existing:
                    target_id = existing[0]
                elif res.latitude is not None and res.longitude is not None:
                    cur.execute("""
                        INSERT INTO core.locations (
                            location_key, country, region, department, city, district, neighborhood, locality,
                            location_precision, geo_ref_version, latitude, longitude, geom
                        ) VALUES (%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s, ST_SetSRID(ST_MakePoint(%s, %s), 4326))
                        RETURNING location_id
                    """, (
                        new_key, res.country, res.region, res.department, res.city, res.district,
                        res.neighborhood, res.locality, res.location_precision, res.geo_ref_version,
                        res.latitude, res.longitude, res.longitude, res.latitude,
                    ))
                    target_id = cur.fetchone()[0]
                else:
                    cur.execute("""
                        INSERT INTO core.locations (
                            location_key, country, region, department, city, district, neighborhood, locality,
                            location_precision, geo_ref_version, latitude, longitude, geom
                        ) VALUES (%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,NULL,NULL,NULL)
                        RETURNING location_id
                    """, (
                        new_key, res.country, res.region, res.department, res.city, res.district,
                        res.neighborhood, res.locality, res.location_precision, res.geo_ref_version,
                    ))
                    target_id = cur.fetchone()[0]

                if target_id != loc_id:
                    cur.execute("UPDATE core.events SET location_id = %s WHERE location_id = %s", (target_id, loc_id))
                    events_updated += cur.rowcount

        if apply:
            conn.commit()

    return {"checked": checked, "changed_rows": changed_rows, "events_updated": events_updated}


def main() -> None:
    parser = argparse.ArgumentParser(description="Re-normalise les lieux actifs avec geo_resolver.")
    parser.add_argument("--apply", action="store_true", help="Applique les corrections en base (sinon dry-run).")
    args = parser.parse_args()
    report = reconcile_locations(apply=args.apply)
    mode = "APPLIED" if args.apply else "DRY_RUN"
    print(f"[{mode}] checked={report['checked']} changed_rows={report['changed_rows']} events_updated={report['events_updated']}")


if __name__ == "__main__":
    main()
