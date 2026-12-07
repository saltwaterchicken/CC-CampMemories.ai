from campmemories.naming import local_from_utc, parse_name


def test_shooter_convention():
    c = parse_name("2026-07-09-ES_0105.MP4")
    assert (c.day, c.shooter, c.camera, c.shot_at) == ("2026-07-09", "ES", "ES", None)


def test_raw_canon():
    c = parse_name("A_0052C615H260807_201130LX_CANON.MP4")
    assert c.day == "2026-08-07"
    assert c.shot_at == "2026-08-07T20:11:30"
    assert c.camera == "Canon-A"


def test_renamed_canon_proxy():
    c = parse_name("2026-07-02-CL_-A_0017C117A260702_195309GE_CANON_Proxy.mov")
    assert c.day == "2026-07-02"
    assert c.shot_at == "2026-07-02T19:53:09"
    assert c.camera == "CL·Canon-A"


def test_other_brands():
    assert parse_name("DSC_2418.MOV").camera == "Nikon"
    assert parse_name("GX010123.MP4").camera == "GoPro"
    assert parse_name("IMG_20260704_101500.MOV").shot_at == "2026-07-04T10:15:00"
    assert parse_name("mystery.mov").camera == "unknown"


def test_utc_creation_time_becomes_local():
    dt = local_from_utc("2026-08-07T23:21:59.000000Z")
    assert dt is not None and dt.tzinfo is None
