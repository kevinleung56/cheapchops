from pathlib import Path

from cheapchop.ingestion.challenges import looks_like_imperva_challenge

FIXTURES = Path(__file__).resolve().parent / "fixtures" / "coles"


def test_detects_pardon_and_incident_pages():
    assert looks_like_imperva_challenge((FIXTURES / "challenge.html").read_bytes())
    assert looks_like_imperva_challenge("<html>Request unsuccessful. Incapsula incident ID: 123-456</html>")


def test_incapsula_resource_only_counts_without_next_data():
    check = b'<script src="/_Incapsula_Resource?SWJIYLWA=719d34d31c8e3a6e"></script>'
    assert looks_like_imperva_challenge(check)
    real = b'<script src="/_Incapsula_Resource"></script><script id="__NEXT_DATA__">{}</script>'
    assert not looks_like_imperva_challenge(real)


def test_real_coles_fixtures_are_not_challenges():
    for name in ("listing.html", "product.html"):
        assert not looks_like_imperva_challenge((FIXTURES / name).read_bytes())
