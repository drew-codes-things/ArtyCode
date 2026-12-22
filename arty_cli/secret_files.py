import fnmatch
import functools
from pathlib import PurePath

SECRET_HOME_FOLDERS = (".ssh", ".gnupg", ".aws", ".azure", ".kube", ".docker", ".config/arty-cli", ".config/Arty",
                       ".config/gh", ".password-store", ".local/share/keyrings", ".config/gcloud", ".config/rclone",
                       ".mozilla", ".config/chromium", ".config/BraveSoftware")
SECRET_HOME_FILES = (".netrc", ".git-credentials", ".npmrc", ".pypirc", ".arty-android.properties",
                     ".config/git/credentials", ".cargo/credentials", ".cargo/credentials.toml",
                     ".gradle/gradle.properties", ".m2/settings.xml", ".gem/credentials",
                     ".terraform.d/credentials.tfrc.json", ".vault-token", ".android/adbkey", ".bash_history",
                     ".zsh_history", ".python_history", ".psql_history", ".mysql_history", ".node_repl_history",
                     ".local/share/fish/fish_history", "token.txt", "service-account.json")
SECRET_HOME_PATTERNS = (".config/*chrome*", "*.jks", "*.keystore", "*.p12", "*.pfx", "*.pem", "*.key")
OWN_SECRET_NAMES = (".env", ".env.*", "id_rsa*", "id_dsa*", "id_ecdsa*", "id_ed25519*", "credentials*", "*.secret",
                    "*.secrets", "secrets.*", "*.secret.*")
SECRET_NAMES = tuple(dict.fromkeys(
    OWN_SECRET_NAMES + tuple(name for name in SECRET_HOME_FILES if "/" not in name)
    + tuple(pattern for pattern in SECRET_HOME_PATTERNS if "/" not in pattern)))
GIT_FOLDER = ".git"
SECRET_FILE_PARTS = tuple(tuple(name.lower().split("/")) for name in SECRET_HOME_FILES if "/" in name)
SECRET_FOLDER_PARTS = tuple(tuple(name.lower().split("/")) for name in (GIT_FOLDER, *SECRET_HOME_FOLDERS))


@functools.lru_cache(maxsize=8192)
def is_secret_name(name: str) -> bool:
    return any(fnmatch.fnmatch(name.lower(), pattern) for pattern in SECRET_NAMES)


def is_secret_place(inside: PurePath) -> bool:
    parts = tuple(part.lower() for part in inside.parts)
    if is_secret_name(inside.name) or any(parts[-len(file):] == file for file in SECRET_FILE_PARTS):
        return True
    return any(
        parts[at:at + len(folder)] == folder for folder in SECRET_FOLDER_PARTS for at in range(len(parts)))
