"""We start Docker and point GitHub Pages to the current tunnel address."""

import json
import os
import re
import shutil
import subprocess
import time
from pathlib import Path
from urllib.error import HTTPError, URLError
from urllib.request import Request, urlopen

ROOT = Path(__file__).resolve().parents[1]


def tunnel_address():
    # Start the public tunnel and the Docker services it depends on.
    subprocess.run(
        ["docker", "compose", "--profile", "public", "up", "-d", "--build"], check=True, cwd=ROOT
    )
    container = subprocess.check_output(
        ["docker", "compose", "ps", "-q", "tunnel"], cwd=ROOT, text=True
    ).strip()
    # Use the container start time to distinguish this tunnel from an earlier run.
    started = subprocess.check_output(
        ["docker", "inspect", "-f", "{{.State.StartedAt}}", container], text=True
    ).strip()
    # Docker retains prior runs' logs. Use only addresses issued since the current container started.
    for attempt in range(30):
        logs = subprocess.check_output(
            ["docker", "logs", "--since", started, container], stderr=subprocess.STDOUT, text=True
        )
        urls = re.findall(r"https://[a-z0-9-]+\.trycloudflare\.com(?=\s*\|)", logs)
        if urls:
            # Use the most recent address if the tunnel has reconnected.
            return urls[-1]
        time.sleep(2)
    raise SystemExit("The tunnel did not print a public URL. Check docker compose logs tunnel.")


def github_token():
    # Prefer the credentials explicitly supplied to this process.
    for name in ("GH_TOKEN", "GITHUB_TOKEN"):
        if os.environ.get(name):
            return os.environ[name]
    # Use the existing GitHub CLI login when no token was supplied.
    if shutil.which("gh"):
        result = subprocess.run(
            ["gh", "auth", "token", "--hostname", "github.com"],
            check=False,
            text=True,
            capture_output=True,
        )
        if result.returncode == 0:
            return result.stdout.strip()
    # WSL can reuse a Windows credential helper. Keep the token on the host.
    env = dict(os.environ, GIT_TERMINAL_PROMPT="0", GCM_INTERACTIVE="Never")
    # Pass the noninteractive settings through to Windows credential helpers.
    env["WSLENV"] = env.get("WSLENV", "") + ":GIT_TERMINAL_PROMPT:GCM_INTERACTIVE"
    for executable in ("git", "git.exe"):
        if shutil.which(executable):
            result = subprocess.run(
                [executable, "-c", "credential.interactive=false", "credential", "fill"],
                check=False,
                input="protocol=https\nhost=github.com\n\n",
                env=env,
                cwd=ROOT,
                capture_output=True,
                text=True,
            )
            # Split only the first equals sign to preserve the complete credential value.
            fields = dict(line.split("=", 1) for line in result.stdout.splitlines() if "=" in line)
            if fields.get("password"):
                return fields["password"]
    raise SystemExit("Sign in with gh auth login or configure your GitHub credential helper.")


def synchronize(address):
    remote = subprocess.check_output(
        ["git", "remote", "get-url", "origin"], cwd=ROOT, text=True
    ).strip()
    # Extract the owner and repository from either an HTTPS or SSH remote.
    name = re.fullmatch(
        r"(?:https://|ssh://git@|git@)github\.com[:/]([\w.-]+/[\w.-]+?)(?:\.git)?", remote
    )
    if not name:
        raise SystemExit("The origin remote must identify a GitHub repository.")
    token = github_token()

    def request(path="", method="GET", payload=None):
        headers = {"Authorization": "Bearer " + token, "Accept": "application/vnd.github+json"}
        url = f"https://api.github.com/repos/{repository}{path}"
        data = None if payload is None else json.dumps(payload).encode()
        with urlopen(Request(url, headers=headers, data=data, method=method), timeout=15) as response:
            # GitHub can return an empty body after a successful update.
            return json.loads(response.read() or b"{}")

    # Resolve renamed repositories before sending a write request.
    repository = name[1]
    info = request()
    repository = info["full_name"]
    # Read the published site URL from GitHub so renamed repositories still work.
    pages_url = request("/pages")["html_url"].rstrip("/") + "/"
    variable = "/actions/variables/PATROL_API_URL"
    value = {"name": "PATROL_API_URL", "value": address}
    try:
        saved = request(variable)["value"]
    except HTTPError as error:
        # A missing variable needs creation. Other API errors must reach the caller.
        if error.code != 404:
            raise
        request("/actions/variables", "POST", value)
    else:
        # Update the stored address only when the current tunnel differs.
        if saved != address:
            request(variable, "PATCH", value)
        # A saved repository variable can be newer than the deployed config. Check what readers receive.
        elif published_address_matches(pages_url, address):
            return pages_url

    # Rebuild the site on its default branch to publish the tunnel address.
    request("/actions/workflows/pages.yml/dispatches", "POST", {"ref": info["default_branch"]})
    for attempt in range(45):
        if published_address_matches(pages_url, address):
            return pages_url
        time.sleep(4)
    raise SystemExit(
        "GitHub has not published the address yet. Check the Publish patrol search workflow."
    )


def published_address_matches(pages_url, address):
    try:
        # Use a unique URL to check the deployed configuration without a cached response.
        with urlopen(pages_url + "config.js?check=" + str(time.time_ns()), timeout=8) as response:
            return (
                response.readline().decode().strip()
                == "window.PATROL_API_URL = " + json.dumps(address) + ";"
            )
    except (HTTPError, URLError, TimeoutError):
        return False


if __name__ == "__main__":
    print(synchronize(tunnel_address()))
