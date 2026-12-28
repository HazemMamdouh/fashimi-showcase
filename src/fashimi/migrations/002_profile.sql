-- Sizes, preferences and reference photos.
CREATE TABLE user_personal_information (
    user_id              bigint PRIMARY KEY REFERENCES users ON DELETE CASCADE,
    full_name            text,
    birthdate            date CHECK (birthdate > '1900-01-01'),
    country              text,
    city                 text,
    gender               text CHECK (gender IN ('female', 'male', 'other')),
    height_cm            numeric(5,1) CHECK (height_cm BETWEEN 80 AND 250),
    weight_kg            numeric(5,1) CHECK (weight_kg BETWEEN 25 AND 350),
    top_size             text,
    bottom_size          text,
    footwear_size        text,
    one_piece_size       text,
    brands               text[] NOT NULL DEFAULT '{}',
    style_preferences    text[] NOT NULL DEFAULT '{}',
    body_description     text,
    profile_image_path   text,
    face_shot_image_path text,
    body_shot_image_path text,
    created_at           timestamptz NOT NULL DEFAULT now(),
    updated_at           timestamptz NOT NULL DEFAULT now()
);
CREATE TRIGGER profile_updated_at BEFORE UPDATE ON user_personal_information
    FOR EACH ROW EXECUTE FUNCTION set_updated_at();

-- How far the user got in onboarding. Each stage requires all earlier ones.
CREATE VIEW user_onboarding AS
SELECT user_id,
    CASE
        WHEN num_nulls(full_name, height_cm, birthdate, gender) > 0      THEN 0
        WHEN num_nulls(top_size, bottom_size, footwear_size) > 0         THEN 1
        WHEN cardinality(style_preferences) = 0                          THEN 2
        WHEN face_shot_image_path IS NULL                                THEN 3
        ELSE 4
    END AS stage
FROM user_personal_information;
