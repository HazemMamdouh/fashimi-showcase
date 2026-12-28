"""Body measurements: a tape measure beats a size label, and a label beats an estimate."""

ME = {"gender": "female", "height_cm": 168, "weight_kg": 60}


def body(person):
    return person.call("GET", "/user/measurements")


def save(person, **fields):
    return person.call("POST", "/user/personal-info", json=fields)


def test_every_source_is_named_and_the_best_one_wins(person):
    person.call("GET", "/user/measurements", 404)
    save(person, **ME)
    assert body(person)["sources"] == {"chest": "estimated", "waist": "estimated", "hip": "estimated"}
    save(person, size_system="UK", top_size="12", bottom_size="14")
    labelled = body(person)
    assert labelled["sources"] == {"chest": "size", "waist": "size", "hip": "size"}
    save(person, waist_cm=71)
    measured = body(person)
    assert (measured["waist_cm"], measured["sources"]["waist"]) == (71, "measured")
    assert measured["chest_cm"] == labelled["chest_cm"]


def test_the_same_size_in_another_country_is_the_same_body(person):
    save(person, **ME, size_system="UK", top_size="12", jacket_size="12", bottom_size="12")
    uk = body(person)
    save(person, size_system="EU", top_size="40", jacket_size="40", bottom_size="40")
    assert body(person) == uk
    save(person, size_system="US", top_size="8", jacket_size="8", bottom_size="8")
    assert body(person) == uk


def test_a_bigger_size_is_a_bigger_body(person):
    save(person, **ME, size_system="UK", bottom_size="8")
    small = body(person)
    save(person, bottom_size="16")
    large = body(person)
    assert large["waist_cm"] > small["waist_cm"]
    assert large["hip_cm"] > small["hip_cm"]


def test_sizes_come_from_the_chart(person):
    save(person, gender="female")
    assert (
        "UK" in person.call("POST", "/user/personal-info", 422, json={"size_system": "UK", "top_size": "99"})["detail"]
    )
    offered = person.call("GET", "/user/size-options", params={"system": "UK", "gender": "female"})
    assert set(offered) == {"top", "jacket", "bottom", "one_piece", "footwear"}
    save(person, size_system="UK", top_size=offered["top"][0], jacket_size=offered["jacket"][-1])


def test_adults_only(person):
    person.call("POST", "/user/personal-info", 422, json={"birthdate": "2015-01-01"})


def test_onboarding_moves_one_screen_at_a_time(person):
    assert person.call("GET", "/user/personal-info")["stage"] == 0
    assert save(person, full_name="T", birthdate="1990-01-01", **ME)["stage"] == 1
    person.add_face()
    assert save(person, city="Cairo")["stage"] == 2
    assert save(person, size_system="UK", top_size="M", bottom_size="12", footwear_size="6")["stage"] == 3
    assert save(person, style_preferences=["Chic"])["stage"] == 4
    assert save(person, fits=["Tops:Slim Fit"])["stage"] == 5
