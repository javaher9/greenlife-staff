"""Print the portable image configuration digest for one tag in a Docker save archive."""
import hashlib
import json
import sys
import tarfile


def config_digest(archive_path, tag):
    with tarfile.open(archive_path, "r:gz") as archive:
        with archive.extractfile("manifest.json") as manifest_file:
            manifest = json.load(manifest_file)
        # Both spellings refer to the local, unqualified tag written by docker save.
        tags = {tag, "docker.io/library/" + tag}
        matches = [entry for entry in manifest if tags.intersection(entry.get("RepoTags") or [])]
        if len(matches) != 1:
            raise ValueError(f"Expected one image manifest for {tag}, found {len(matches)}")
        with archive.extractfile(matches[0]["Config"]) as config_file:
            config_bytes = config_file.read()
    config = json.loads(config_bytes)
    revision = tag.rsplit(":", 1)[1]
    if (config["os"], config["architecture"]) != ("linux", "amd64"):
        raise ValueError("Unexpected platform in saved image configuration")
    if config["config"]["Labels"].get("org.opencontainers.image.revision") != revision:
        raise ValueError("Saved image revision does not match its release tag")
    return "sha256:" + hashlib.sha256(config_bytes).hexdigest()


if __name__ == "__main__":
    print(config_digest(*sys.argv[1:]))
