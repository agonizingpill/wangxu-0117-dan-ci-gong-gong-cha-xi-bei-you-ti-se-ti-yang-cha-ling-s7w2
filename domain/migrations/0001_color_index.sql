-- Derived color index that narrows the per-cup comparison inside one glaze family.
-- A build generation exists per (family, chart revision). Batches checkpoint by
-- the last indexed cup code; entries are upserted so a resumed retry never duplicates.
CREATE TABLE IF NOT EXISTS glaze_index_builds (
    family TEXT NOT NULL REFERENCES glaze_families(code),
    revision INTEGER NOT NULL CHECK(revision>0),
    state TEXT NOT NULL CHECK(state IN ('building','ready','superseded')),
    cursor_cup TEXT,
    batch_size INTEGER NOT NULL DEFAULT 200 CHECK(batch_size>0),
    scanned_count INTEGER NOT NULL DEFAULT 0 CHECK(scanned_count>=0),
    entry_count INTEGER NOT NULL DEFAULT 0 CHECK(entry_count>=0),
    created_at INTEGER NOT NULL,
    updated_at INTEGER NOT NULL,
    finished_at INTEGER,
    note TEXT NOT NULL DEFAULT '',
    PRIMARY KEY(family,revision),
    FOREIGN KEY(family,revision) REFERENCES glaze_editions(family,revision)
);

CREATE TABLE IF NOT EXISTS glaze_index_entries (
    family TEXT NOT NULL REFERENCES glaze_families(code),
    revision INTEGER NOT NULL CHECK(revision>0),
    cup TEXT NOT NULL REFERENCES spare_cups(code),
    finish TEXT NOT NULL CHECK(finish IN ('matte','gloss')),
    lightness REAL NOT NULL,
    a_axis REAL NOT NULL,
    b_axis REAL NOT NULL,
    height_mm REAL NOT NULL,
    cell_light INTEGER NOT NULL,
    cell_a_axis INTEGER NOT NULL,
    cell_b_axis INTEGER NOT NULL,
    built_revision INTEGER NOT NULL,
    indexed_at INTEGER NOT NULL,
    PRIMARY KEY(family,revision,cup),
    FOREIGN KEY(family,revision) REFERENCES glaze_editions(family,revision)
);

-- Exact necessary-condition bounding box: every eligible cup lies inside these ranges.
CREATE INDEX IF NOT EXISTS glaze_index_color_box
    ON glaze_index_entries(family, revision, finish, lightness, a_axis, b_axis, height_mm);

-- Coarse color cells let a rebuild describe the covered color range.
CREATE INDEX IF NOT EXISTS glaze_index_color_cells
    ON glaze_index_entries(family, revision, cell_light, cell_a_axis, cell_b_axis);
