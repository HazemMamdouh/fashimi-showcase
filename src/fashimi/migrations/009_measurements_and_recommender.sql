-- Body measurements, size charts, poses, and what the recommender needs to know about a garment.

ALTER TABLE user_personal_information
    ADD COLUMN size_system text CHECK (size_system IN ('UK', 'EU', 'US')),
    ADD COLUMN jacket_size text,
    ADD COLUMN chest_cm    numeric(5,1) CHECK (chest_cm  BETWEEN 50 AND 200),
    ADD COLUMN waist_cm    numeric(5,1) CHECK (waist_cm  BETWEEN 40 AND 200),
    ADD COLUMN hip_cm      numeric(5,1) CHECK (hip_cm    BETWEEN 50 AND 200),
    ADD COLUMN inseam_cm   numeric(5,1) CHECK (inseam_cm BETWEEN 40 AND 120),
    ADD COLUMN fits        text[] NOT NULL DEFAULT '{}';

-- Typical high-street values. Each row says which body a label is cut for.
CREATE TABLE size_charts (
    size_range  text NOT NULL CHECK (size_range IN ('women', 'men')),
    garment     text NOT NULL CHECK (garment IN ('top', 'jacket', 'bottom', 'one_piece', 'footwear')),
    size_system text NOT NULL CHECK (size_system IN ('UK', 'EU', 'US')),
    label       text NOT NULL,
    position    smallint NOT NULL,
    chest_cm    numeric(5,1),
    waist_cm    numeric(5,1),
    hip_cm      numeric(5,1),
    foot_cm     numeric(4,1),
    PRIMARY KEY (size_range, garment, size_system, label)
);

-- Women: one table of bodies, relabelled per country and shared by four garments.
INSERT INTO size_charts (size_range, garment, size_system, label, position, chest_cm, waist_cm, hip_cm)
SELECT 'women', g.garment, s.size_system, (b.uk + s.shift)::text, 100 + b.uk, b.chest, b.waist, b.hip
FROM (VALUES (4, 78, 60, 86), (6, 80.5, 62.5, 88.5), (8, 83, 65, 91), (10, 88, 70, 96), (12, 93, 75, 101),
             (14, 98, 80, 106), (16, 103, 85, 111), (18, 110, 92, 117), (20, 116, 98, 123), (22, 122, 104, 129))
         AS b (uk, chest, waist, hip)
CROSS JOIN (VALUES ('UK', 0), ('EU', 28), ('US', -4)) AS s (size_system, shift)
CROSS JOIN (VALUES ('top'), ('jacket'), ('bottom'), ('one_piece')) AS g (garment);

-- Men: jackets run by chest and trousers by waist, in inches for UK and US.
INSERT INTO size_charts (size_range, garment, size_system, label, position, chest_cm, waist_cm)
SELECT 'men', 'jacket', s.size_system, (inch + s.shift)::text, 100 + inch, round(inch * 2.54, 1), round(inch * 2.54 - 15, 1)
FROM generate_series(34, 52, 2) AS inch
CROSS JOIN (VALUES ('UK', 0), ('EU', 10), ('US', 0)) AS s (size_system, shift);

INSERT INTO size_charts (size_range, garment, size_system, label, position, waist_cm, hip_cm)
SELECT 'men', 'bottom', s.size_system, (inch + s.shift)::text, 100 + inch, round(inch * 2.54, 1), round(inch * 2.54 * 0.8 + 32, 1)
FROM generate_series(28, 44, 2) AS inch
CROSS JOIN (VALUES ('UK', 0), ('EU', 16), ('US', 0)) AS s (size_system, shift);

-- Letter sizes, the same in all three systems.
INSERT INTO size_charts (size_range, garment, size_system, label, position, chest_cm, waist_cm, hip_cm)
SELECT b.size_range, g.garment, s.size_system, b.label, b.position, b.chest, b.waist, b.hip
FROM (VALUES ('women', 'XS', 1, 80.5, 62.5, 88.5), ('women', 'S', 2, 85, 67, 93), ('women', 'M', 3, 92, 74, 100),
             ('women', 'L', 4, 99, 81, 107), ('women', 'XL', 5, 107, 89, 115), ('women', 'XXL', 6, 116, 98, 123),
             ('men', 'XS', 1, 87, 72, 87), ('men', 'S', 2, 93, 78, 92), ('men', 'M', 3, 100, 85, 98),
             ('men', 'L', 4, 107, 92, 104), ('men', 'XL', 5, 115, 100, 111), ('men', 'XXL', 6, 124, 110, 119),
             ('men', 'XXXL', 7, 133, 120, 127)) AS b (size_range, label, position, chest, waist, hip)
CROSS JOIN (VALUES ('UK'), ('EU'), ('US')) AS s (size_system)
CROSS JOIN (VALUES ('top'), ('jacket'), ('bottom'), ('one_piece')) AS g (garment)
ON CONFLICT DO NOTHING;

INSERT INTO size_charts (size_range, garment, size_system, label, position, foot_cm)
SELECT r.size_range, 'footwear', s.size_system,
       trim_scale(CASE s.size_system WHEN 'UK' THEN n.uk WHEN 'US' THEN n.uk + r.us_shift ELSE n.uk + 33 END)::text,
       100 + n.uk * 2, round(n.uk * 0.8467 + 18.6, 1)
FROM (VALUES ('women', 2, 3, 9), ('men', 1, 6, 13)) AS r (size_range, us_shift, low, high)
CROSS JOIN LATERAL generate_series(r.low::numeric, r.high, 0.5) AS n (uk)
CROSS JOIN (VALUES ('UK'), ('EU'), ('US')) AS s (size_system);

-- One body from whatever the user told us. A tape measure beats a size label, and a label beats an
-- estimate from height and weight. `sources` says which one was used, so the app can show it.
CREATE FUNCTION body_measurements(p_user_id bigint)
RETURNS TABLE (height_cm numeric, weight_kg numeric, chest_cm numeric, waist_cm numeric, hip_cm numeric,
               inseam_cm numeric, sources jsonb) LANGUAGE sql STABLE AS $$
    WITH p AS (
        SELECT i.*, CASE i.gender WHEN 'male' THEN 'men' ELSE 'women' END AS size_range,
               COALESCE(i.height_cm, 170) AS h
        FROM user_personal_information i WHERE i.user_id = p_user_id
    ), label AS (
        SELECT avg(c.chest_cm) FILTER (WHERE c.garment IN ('top', 'jacket'))    AS upper_chest,
               avg(c.chest_cm) FILTER (WHERE c.garment = 'one_piece')           AS dress_chest,
               avg(c.waist_cm) FILTER (WHERE c.garment = 'bottom')              AS lower_waist,
               avg(c.waist_cm) FILTER (WHERE c.garment <> 'bottom')             AS upper_waist,
               avg(c.hip_cm)   FILTER (WHERE c.garment = 'bottom')              AS lower_hip,
               avg(c.hip_cm)   FILTER (WHERE c.garment = 'one_piece')           AS dress_hip
        FROM p JOIN size_charts c
          ON c.size_range = p.size_range AND c.size_system = COALESCE(p.size_system, 'UK')
         AND (c.garment, c.label) IN (('top', p.top_size), ('jacket', p.jacket_size),
                                      ('bottom', p.bottom_size), ('one_piece', p.one_piece_size))
    ), guess AS (
        -- Girth grows with the square root of weight over height.
        SELECT sqrt(COALESCE(p.weight_kg, 22 * (p.h / 100) ^ 2) / p.h) AS g FROM p
    ), all_values AS (
        SELECT p.*, COALESCE(l.upper_chest, l.dress_chest) AS label_chest, COALESCE(l.lower_waist, l.upper_waist) AS label_waist,
               COALESCE(l.lower_hip, l.dress_hip) AS label_hip, g.g
        FROM p CROSS JOIN label l CROSS JOIN guess g
    )
    SELECT h, COALESCE(weight_kg, round((22 * (h / 100) ^ 2)::numeric, 1)),
           round(COALESCE(chest_cm, label_chest, g * CASE size_range WHEN 'men' THEN 160 ELSE 148 END), 1),
           round(COALESCE(waist_cm, label_waist, g * CASE size_range WHEN 'men' THEN 136 ELSE 121 END), 1),
           round(COALESCE(hip_cm,   label_hip,   g * CASE size_range WHEN 'men' THEN 156 ELSE 162 END), 1),
           round(COALESCE(inseam_cm, h * 0.46), 1),
           jsonb_build_object(
               'chest', CASE WHEN chest_cm IS NOT NULL THEN 'measured' WHEN label_chest IS NOT NULL THEN 'size' ELSE 'estimated' END,
               'waist', CASE WHEN waist_cm IS NOT NULL THEN 'measured' WHEN label_waist IS NOT NULL THEN 'size' ELSE 'estimated' END,
               'hip',   CASE WHEN hip_cm   IS NOT NULL THEN 'measured' WHEN label_hip   IS NOT NULL THEN 'size' ELSE 'estimated' END)
    FROM all_values;
$$;

-- Onboarding follows the app: about you, selfie, measurements, styles, fits.
CREATE OR REPLACE VIEW user_onboarding AS
SELECT user_id,
    CASE
        WHEN num_nulls(full_name, height_cm, birthdate, gender) > 0            THEN 0
        WHEN face_shot_image_path IS NULL                                      THEN 1
        WHEN num_nulls(size_system, top_size, bottom_size, footwear_size) > 0  THEN 2
        WHEN cardinality(style_preferences) = 0                                THEN 3
        WHEN cardinality(fits) = 0                                             THEN 4
        ELSE 5
    END AS stage
FROM user_personal_information;

-- Garments: the photo they came from, and their place in the recommender's vector space.
ALTER TABLE closet_items
    ADD COLUMN scan_id   uuid,
    ADD COLUMN formality real CHECK (formality BETWEEN 0 AND 1),
    ADD COLUMN embedding real[] CHECK (cardinality(embedding) = 512);
CREATE INDEX closet_items_scan ON closet_items (scan_id) WHERE scan_id IS NOT NULL;
-- The archive keeps its own column last, so its rows must match by name from now on.
ALTER TABLE archive_closet_items
    ADD COLUMN scan_id   uuid,
    ADD COLUMN formality real,
    ADD COLUMN embedding real[];

-- The pose is part of what makes two renders the same.
ALTER TABLE user_try_ons    ADD COLUMN pose text NOT NULL DEFAULT 'suggested';
ALTER TABLE archive_try_ons ADD COLUMN pose text NOT NULL DEFAULT 'suggested';
DROP INDEX one_render_per_look;
CREATE UNIQUE INDEX one_render_per_look ON user_try_ons (user_id, avatar_id, items_used, pose)
    WHERE kind = 'try_on' AND status <> 'Failed';

-- Why the recommender chose an outfit.
ALTER TABLE recommendations ADD COLUMN breakdown jsonb NOT NULL DEFAULT '{}';
