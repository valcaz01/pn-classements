"""Installation interactive du secret uniquement sur le serveur PN."""
import getpass
import os
from pathlib import Path
import tempfile


def main():
    directory = Path("/opt/pn/lock")
    if os.geteuid() != 0 or not directory.is_dir():
        raise SystemExit("À lancer dans la console du serveur PN avec le compte root.")
    if not os.isatty(0):
        raise SystemExit("Un terminal interactif est nécessaire.")
    secret = getpass.getpass("Mot de passe Forumactif du compte Admin (saisie masquée) : ")
    if not secret:
        raise SystemExit("Activation annulée.")
    with tempfile.NamedTemporaryFile(dir=directory, delete=False, mode="w", encoding="utf-8") as f:
        os.fchmod(f.fileno(), 0o600)
        f.write(secret)
        f.flush()
        os.fsync(f.fileno())
    os.replace(f.name, directory / "boutique-forum.secret")
    print("Secret enregistré. Le bot vérifiera la connexion au prochain passage.")


if __name__ == "__main__":
    main()
