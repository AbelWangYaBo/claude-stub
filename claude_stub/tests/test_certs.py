import datetime as dt

from cryptography import x509
from cryptography.hazmat.primitives import serialization

from claude_stub import certs


def load(path):
    return x509.load_pem_x509_certificate(path.read_bytes())


def test_ensure_reuses_ca_and_regenerates_leaf(tmp_path):
    first = certs.ensure(tmp_path, "api.anthropic.com")
    ca_pem = first["ca"].read_bytes()
    leaf_pem = first["leaf"].read_bytes()

    second = certs.ensure(tmp_path, "api.anthropic.com")

    assert second["ca"].read_bytes() == ca_pem
    assert second["leaf"].read_bytes() != leaf_pem


def test_private_keys_are_readable_only_by_the_owner(tmp_path):
    paths = certs.ensure(tmp_path, "api.anthropic.com")

    for name in ("ca_key", "leaf_key"):
        assert oct(paths[name].stat().st_mode & 0o777) == "0o600", name


def test_leaf_is_issued_by_ca_for_the_hostname(tmp_path):
    paths = certs.ensure(tmp_path, "api.anthropic.com")

    ca_cert = x509.load_pem_x509_certificate(paths["ca"].read_bytes())
    leaf_cert = x509.load_pem_x509_certificate(paths["leaf"].read_bytes())

    leaf_cert.verify_directly_issued_by(ca_cert)
    san = leaf_cert.extensions.get_extension_for_class(x509.SubjectAlternativeName).value
    assert san.get_values_for_type(x509.DNSName) == ["api.anthropic.com"]


def test_certificates_cover_thirty_years_without_a_restart(tmp_path):
    paths = certs.ensure(tmp_path, "api.anthropic.com")
    now = dt.datetime.now(dt.timezone.utc)
    thirty_years = dt.timedelta(days=365 * 30)

    leaf, ca = load(paths["leaf"]), load(paths["ca"])

    assert leaf.not_valid_after_utc - now > thirty_years
    assert ca.not_valid_after_utc >= leaf.not_valid_after_utc
    assert paths["ca_renewed"] is False


def test_short_lived_ca_is_replaced_at_startup(tmp_path):
    # 旧版本留下的 CA 只有一年，签不出覆盖 30 年的叶证书，启动时要自动换新。
    paths = certs.ensure(tmp_path, "api.anthropic.com")
    short_cert, short_key = certs._build_ca(dt.datetime.now(dt.timezone.utc), days=365)
    paths["ca"].write_bytes(short_cert.public_bytes(serialization.Encoding.PEM))
    certs._write_private(paths["ca_key"], certs._private_pem(short_key))
    short_pem = paths["ca"].read_bytes()

    paths = certs.ensure(tmp_path, "api.anthropic.com")

    assert paths["ca_renewed"] is True
    ca_pem = paths["ca"].read_bytes()
    # 新的 CA 排在文件最前面，叶证书由它签发。
    now = dt.datetime.now(dt.timezone.utc)
    assert load(paths["ca"]).not_valid_after_utc - now > dt.timedelta(days=365 * 30)
    load(paths["leaf"]).verify_directly_issued_by(load(paths["ca"]))
    assert short_pem.strip() not in paths["leaf"].read_bytes()
    # 旧的 CA 留在文件里：换新之前启动的 Claude Code 会话仍然信任它，不用重开。
    assert short_pem.strip() in ca_pem
    assert not certs.ensure(tmp_path, "api.anthropic.com")["ca_renewed"]  # 再启动不会又换一次
    assert certs.ensure(tmp_path, "api.anthropic.com")["ca"].read_bytes() == ca_pem
