"""生成本地 CA 和冒充官方域名用的叶证书。"""
import datetime as dt
from pathlib import Path

from cryptography import x509
from cryptography.hazmat.primitives import hashes, serialization
from cryptography.hazmat.primitives.asymmetric import rsa
from cryptography.x509.oid import ExtendedKeyUsageOID, NameOID

CA_CERT = "ca.pem"
CA_KEY = "ca-key.pem"
LEAF_CERT = "leaf.pem"
LEAF_KEY = "leaf-key.pem"

# 服务要能不间断运行 30 年，证书有效期必须盖住这个时长并留出余量。叶证书只在启动时签发，
# 所以它的有效期本身就要超过 30 年。
CA_DAYS = 365 * 40
LEAF_DAYS = 365 * 35
# CA 的剩余有效期不够再签一张完整有效期的叶证书时，启动时就换一个新的。
RENEWAL_MARGIN = dt.timedelta(days=30)


def _key_usage(**flags) -> x509.KeyUsage:
    base = dict(
        digital_signature=False,
        content_commitment=False,
        key_encipherment=False,
        data_encipherment=False,
        key_agreement=False,
        key_cert_sign=False,
        crl_sign=False,
        encipher_only=False,
        decipher_only=False,
    )
    return x509.KeyUsage(**(base | flags))


def _private_pem(key: rsa.RSAPrivateKey) -> bytes:
    return key.private_bytes(
        serialization.Encoding.PEM, serialization.PrivateFormat.TraditionalOpenSSL, serialization.NoEncryption()
    )


def _write_private(path: Path, data: bytes) -> None:
    path.write_bytes(data)
    path.chmod(0o600)


def _build_ca(now: dt.datetime, days: int = CA_DAYS) -> tuple[x509.Certificate, rsa.RSAPrivateKey]:
    key = rsa.generate_private_key(public_exponent=65537, key_size=2048)
    name = x509.Name([x509.NameAttribute(NameOID.COMMON_NAME, "claude-stub local CA")])
    cert = (
        x509.CertificateBuilder()
        .subject_name(name)
        .issuer_name(name)
        .public_key(key.public_key())
        .serial_number(x509.random_serial_number())
        .not_valid_before(now - dt.timedelta(days=1))
        .not_valid_after(now + dt.timedelta(days=days))
        .add_extension(x509.BasicConstraints(ca=True, path_length=0), critical=True)
        .add_extension(_key_usage(key_cert_sign=True, crl_sign=True), critical=True)
        .add_extension(x509.SubjectKeyIdentifier.from_public_key(key.public_key()), critical=False)
        .sign(key, hashes.SHA256())
    )
    return cert, key


def _build_leaf(
    ca_cert: x509.Certificate, ca_key: rsa.RSAPrivateKey, hostname: str, now: dt.datetime
) -> tuple[x509.Certificate, rsa.RSAPrivateKey]:
    key = rsa.generate_private_key(public_exponent=65537, key_size=2048)
    cert = (
        x509.CertificateBuilder()
        .subject_name(x509.Name([x509.NameAttribute(NameOID.COMMON_NAME, hostname)]))
        .issuer_name(ca_cert.subject)
        .public_key(key.public_key())
        .serial_number(x509.random_serial_number())
        .not_valid_before(now - dt.timedelta(days=1))
        .not_valid_after(now + dt.timedelta(days=LEAF_DAYS))
        .add_extension(x509.SubjectAlternativeName([x509.DNSName(hostname)]), critical=False)
        .add_extension(x509.BasicConstraints(ca=False, path_length=None), critical=True)
        .add_extension(_key_usage(digital_signature=True, key_encipherment=True), critical=True)
        .add_extension(x509.ExtendedKeyUsage([ExtendedKeyUsageOID.SERVER_AUTH]), critical=False)
        .add_extension(x509.AuthorityKeyIdentifier.from_issuer_public_key(ca_cert.public_key()), critical=False)
        .sign(ca_key, hashes.SHA256())
    )
    return cert, key


def ensure(certs_dir: Path, hostname: str) -> dict:
    """保证 CA 和叶证书都在，返回四个文件的路径，外加 ca_renewed 表示这次有没有换新的 CA。

    CA 在缺失时生成，在剩余有效期不够签一张完整有效期的叶证书时换新；叶证书每次重新生成，
    SAN 就是 hostname，所以换了域名重启即可。
    """
    certs_dir.mkdir(parents=True, exist_ok=True)
    paths = {
        "ca": certs_dir / CA_CERT,
        "ca_key": certs_dir / CA_KEY,
        "leaf": certs_dir / LEAF_CERT,
        "leaf_key": certs_dir / LEAF_KEY,
    }
    now = dt.datetime.now(dt.timezone.utc)
    have_ca = paths["ca"].exists() and paths["ca_key"].exists()
    ca_renewed = False
    previous = b""
    if have_ca:
        previous = paths["ca"].read_bytes()
        remaining = x509.load_pem_x509_certificate(previous).not_valid_after_utc - now
        ca_renewed = remaining < dt.timedelta(days=LEAF_DAYS) + RENEWAL_MARGIN
    if ca_renewed or not have_ca:
        ca_cert, ca_key = _build_ca(now)
        ca_pem = ca_cert.public_bytes(serialization.Encoding.PEM)
        _write_private(paths["ca_key"], _private_pem(ca_key))
        # 换新时把旧的 CA 留在文件里。换新之前启动的 Claude Code 会话信任的还是旧 CA，所以不用重开。
        # 文件里新 CA 排在最前面，下面读的都是第一个证书。
        paths["ca"].write_bytes(ca_pem + (previous if ca_renewed else b""))
    paths["ca_renewed"] = ca_renewed
    ca_cert = x509.load_pem_x509_certificate(paths["ca"].read_bytes())
    ca_key = serialization.load_pem_private_key(paths["ca_key"].read_bytes(), password=None)
    leaf_cert, leaf_key = _build_leaf(ca_cert, ca_key, hostname, dt.datetime.now(dt.timezone.utc))
    # 叶证书文件里带上 CA，客户端一步就能验到根。
    ca_pem = ca_cert.public_bytes(serialization.Encoding.PEM)
    paths["leaf"].write_bytes(leaf_cert.public_bytes(serialization.Encoding.PEM) + ca_pem)
    _write_private(paths["leaf_key"], _private_pem(leaf_key))
    return paths
