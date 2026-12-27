#!/usr/bin/env python3
"""Compute the percentage of deforested area within a 5.5 km road buffer.

The GeoJSON layers are in WGS84 (EPSG:4326). They are projected to SIRGAS
2000 / UTM zone 20S (EPSG:31980, metres) before buffering and area
calculation. The area calculation is split into disjoint tiles, and exact
vector intersection areas are summed. Independent worker processes process
the tiles in parallel for speed and low memory usage.
"""

import csv
import json
import math
import os
import subprocess
import sys
import time

import duckdb

BASE_DIR = os.path.dirname(os.path.abspath(__file__))
DATA_DIR = os.path.join(BASE_DIR, "benchmark", "datasets", "deforestation")
ROADS_PATH = os.path.join(DATA_DIR, "roads.geojson")
DEFORESTED_PATH = os.path.join(DATA_DIR, "deforestedArea.geojson")
OUTPUT_PATH = os.path.join(BASE_DIR, "pred_results", "deforestation_rate.csv")

TARGET_CRS = "EPSG:31980"
BUFFER_M = 5500.0
TILE_SIZE = 25000.0
WORKERS = max(1, min(16, os.cpu_count() or 1))

DB_PATH = os.path.join(BASE_DIR, "_deforestation_work.duckdb")
TILES_PATH = os.path.join(BASE_DIR, "_deforestation_tiles.json")


def sql_path(path):
    return "'" + path.replace("'", "''") + "'"


def load_spatial(con):
    try:
        con.execute("LOAD spatial")
    except Exception:
        con.execute("INSTALL spatial")
        con.execute("LOAD spatial")


def tile_query(tile):
    x0, x1, y0, y1 = tile
    return f"""
        WITH expanded_tile AS (
            SELECT ST_MakeEnvelope(
                {x0 - BUFFER_M}, {y0 - BUFFER_M},
                {x1 + BUFFER_M}, {y1 + BUFFER_M}
            ) AS geom
        ),
        tile_geom AS (
            SELECT ST_MakeEnvelope({x0}, {y0}, {x1}, {y1}) AS geom
        ),
        selected_roads AS (
            SELECT r.geom
            FROM roads r, expanded_tile e
            WHERE ST_Intersects(r.geom, e.geom)
        ),
        road_union AS (
            SELECT ST_Union_Agg(geom) AS geom FROM selected_roads
        ),
        buffered AS (
            SELECT ST_Buffer(geom, {BUFFER_M}) AS geom FROM road_union
        ),
        clipped AS (
            SELECT ST_Intersection(b.geom, t.geom) AS geom
            FROM buffered b, tile_geom t
        )
        SELECT
            COALESCE(ST_Area(c.geom), 0) / 1e6 AS buffer_area_km2,
            COALESCE((
                SELECT SUM(ST_Area(ST_Intersection(c.geom, p.geom))) / 1e6
                FROM deff_parts p
                WHERE p.maxx >= {x0} AND p.minx <= {x1}
                  AND p.maxy >= {y0} AND p.miny <= {y1}
                  AND c.geom IS NOT NULL
            ), 0) AS intersection_area_km2
        FROM clipped c
    """


def worker_main(worker_index, num_workers):
    result_path = os.path.join(BASE_DIR, f"_deforestation_result_{worker_index}.json")
    try:
        with open(TILES_PATH, encoding="utf-8") as f:
            tiles = json.load(f)
        my_tiles = tiles[worker_index::num_workers]
        con = duckdb.connect(DB_PATH, read_only=True)
        con.execute("LOAD spatial")
        con.execute("SET geometry_always_xy = true")
        con.execute("SET memory_limit = '2GB'")
        con.execute("SET threads = 1")
        buffer_total = 0.0
        intersection_total = 0.0
        for tile in my_tiles:
            row = con.execute(tile_query(tile)).fetchone()
            buffer_total += float(row[0] or 0.0)
            intersection_total += float(row[1] or 0.0)
        con.close()
        with open(result_path, "w", encoding="utf-8") as f:
            json.dump(
                {
                    "buffer_area_km2": buffer_total,
                    "intersection_area_km2": intersection_total,
                },
                f,
            )
    except Exception as exc:
        with open(result_path, "w", encoding="utf-8") as f:
            json.dump({"error": repr(exc)}, f)
        raise


def main():
    start = time.time()
    if not os.path.exists(ROADS_PATH):
        raise FileNotFoundError(ROADS_PATH)
    if not os.path.exists(DEFORESTED_PATH):
        raise FileNotFoundError(DEFORESTED_PATH)

    for suffix in ("", ".wal"):
        path = DB_PATH + suffix
        if os.path.exists(path):
            os.remove(path)

    con = duckdb.connect(DB_PATH)
    load_spatial(con)
    con.execute("SET geometry_always_xy = true")
    con.execute("SET memory_limit = '4GB'")

    con.execute(
        f"""
        CREATE TABLE roads AS
        SELECT ST_Transform(geom, 'EPSG:4326', '{TARGET_CRS}') AS geom
        FROM ST_Read({sql_path(ROADS_PATH)})
        """
    )
    con.execute(
        f"""
        CREATE TABLE deff AS
        SELECT ST_Transform(geom, 'EPSG:4326', '{TARGET_CRS}') AS geom
        FROM ST_Read({sql_path(DEFORESTED_PATH)})
        """
    )
    # Split the MultiPolygon into individual polygons and repair each one
    # locally. This is much faster than validating the whole MultiPolygon.
    con.execute(
        """
        CREATE TABLE deff_parts AS
        WITH parts AS (
            SELECT UNNEST(ST_Dump(geom)) AS part FROM deff
        ),
        valid_parts AS (
            SELECT ST_CollectionExtract(ST_MakeValid(part.geom), 3) AS geom
            FROM parts
        )
        SELECT
            geom,
            ST_XMin(geom) AS minx,
            ST_XMax(geom) AS maxx,
            ST_YMin(geom) AS miny,
            ST_YMax(geom) AS maxy
        FROM valid_parts
        WHERE geom IS NOT NULL AND NOT ST_IsEmpty(geom) AND ST_Area(geom) > 0
        """
    )

    road_bounds = con.execute(
        "SELECT ST_XMin(ST_Extent_Agg(geom)), ST_XMax(ST_Extent_Agg(geom)), "
        "ST_YMin(ST_Extent_Agg(geom)), ST_YMax(ST_Extent_Agg(geom)) FROM roads"
    ).fetchone()
    def_bounds = con.execute(
        "SELECT MIN(minx), MAX(maxx), MIN(miny), MAX(maxy) FROM deff_parts"
    ).fetchone()
    total_deforested_km2 = con.execute(
        "SELECT SUM(ST_Area(geom)) / 1e6 FROM deff_parts"
    ).fetchone()[0]
    con.close()

    xmin = min(road_bounds[0] - BUFFER_M, def_bounds[0])
    xmax = max(road_bounds[1] + BUFFER_M, def_bounds[1])
    ymin = min(road_bounds[2] - BUFFER_M, def_bounds[2])
    ymax = max(road_bounds[3] + BUFFER_M, def_bounds[3])

    nx = math.ceil((xmax - xmin) / TILE_SIZE)
    ny = math.ceil((ymax - ymin) / TILE_SIZE)
    tiles = []
    for i in range(nx):
        for j in range(ny):
            tiles.append(
                [
                    xmin + i * TILE_SIZE,
                    min(xmin + (i + 1) * TILE_SIZE, xmax),
                    ymin + j * TILE_SIZE,
                    min(ymin + (j + 1) * TILE_SIZE, ymax),
                ]
            )
    with open(TILES_PATH, "w", encoding="utf-8") as f:
        json.dump(tiles, f)

    num_workers = min(WORKERS, len(tiles))
    worker_files = [
        os.path.join(BASE_DIR, f"_deforestation_result_{i}.json")
        for i in range(num_workers)
    ]
    processes = []
    for i in range(num_workers):
        processes.append(
            subprocess.Popen(
                [
                    sys.executable,
                    os.path.abspath(__file__),
                    "--worker",
                    str(i),
                    str(num_workers),
                ],
                stdout=subprocess.DEVNULL,
                stderr=subprocess.DEVNULL,
            )
        )

    for p in processes:
        p.wait()
    for i, (p, result_path) in enumerate(zip(processes, worker_files)):
        if p.returncode != 0 or not os.path.exists(result_path):
            raise RuntimeError(f"Worker {i} failed with exit code {p.returncode}")

    buffer_total_km2 = 0.0
    intersection_total_km2 = 0.0
    for result_path in worker_files:
        with open(result_path, encoding="utf-8") as f:
            result = json.load(f)
        if "error" in result:
            raise RuntimeError(result["error"])
        buffer_total_km2 += result["buffer_area_km2"]
        intersection_total_km2 += result["intersection_area_km2"]

    percentage = (
        intersection_total_km2 / buffer_total_km2 * 100.0
        if buffer_total_km2 > 0
        else 0.0
    )

    os.makedirs(os.path.dirname(OUTPUT_PATH), exist_ok=True)
    with open(OUTPUT_PATH, "w", newline="", encoding="utf-8") as f:
        writer = csv.writer(f)
        writer.writerow(["percentage_deforestation"])
        writer.writerow([f"{percentage:.10f}"])

    print(f"Buffer area: {buffer_total_km2:.6f} km^2")
    print(f"Deforested area in buffer: {intersection_total_km2:.6f} km^2")
    print(f"Total deforested area: {total_deforested_km2:.6f} km^2")
    print(f"Percentage deforestation: {percentage:.10f}")
    print(f"Saved: {OUTPUT_PATH}")
    print(f"Elapsed: {time.time() - start:.1f} s")

    # Clean up temporary database and worker files.
    cleanup_paths = [DB_PATH, DB_PATH + ".wal", TILES_PATH] + worker_files
    for path in cleanup_paths:
        try:
            if os.path.exists(path):
                os.remove(path)
        except OSError:
            pass


if __name__ == "__main__":
    if len(sys.argv) >= 4 and sys.argv[1] == "--worker":
        worker_main(int(sys.argv[2]), int(sys.argv[3]))
    else:
        main()
