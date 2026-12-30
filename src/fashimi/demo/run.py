"""Walks one person through the whole product over the public API, and saves every picture on the way.

fashimi demo --selfie me.jpg --photo outfit.jpg --name Sam --birthdate 1990-05-01 --gender male --height 180 \
             --weight 80 --top M --bottom 32 --shoes 9
"""

import secrets
import time
from collections.abc import Callable
from pathlib import Path
from typing import Any
from urllib.parse import urlsplit

import httpx
from PIL import Image, ImageDraw


class Demo:
    def __init__(self, base: str = "http://localhost:8000", out: str | Path = "results") -> None:
        self.http = httpx.Client(base_url=base, timeout=300)
        self.out = Path(out)
        self.out.mkdir(parents=True, exist_ok=True)

    def call(self, method: str, path: str, **kwargs: Any) -> Any:
        response = self.http.request(method, path, **kwargs)
        if response.status_code >= 400:
            try:
                problem = response.json()["detail"]
            except (ValueError, KeyError):
                problem = response.text[:300]
            raise SystemExit(f"{method} {path}: {problem}")
        return response.json() if "json" in response.headers.get("content-type", "") else response

    def _wait(self, look: Callable[[], Any], minutes: int = 20) -> Any:
        end = time.monotonic() + minutes * 60
        while time.monotonic() < end:
            if (found := look()) is not None:
                return found
            time.sleep(2)
        raise SystemExit("This took too long. See the server's log.")

    def _save(self, path: str, name: str) -> Path:
        target = self.out / name
        target.write_bytes(self.call("GET", path).content)
        return target

    def sign_up(self, email: str | None = None, password: str | None = None) -> None:
        """A new local account. The confirmation email is read from the local mailbox."""
        email = email or f"demo-{secrets.token_hex(4)}@example.com"
        password = password or secrets.token_urlsafe(14)
        self.call("POST", "/create-user", json={"email": email, "password": password})
        mail = self.call("GET", "/dev/mailbox", params={"email": email})[0]
        link = urlsplit(mail["link"])
        self.call("GET", f"{link.path}?{link.query}")
        token = self.call("POST", "/token", data={"username": email, "password": password})["access_token"]
        self.http.headers["Authorization"] = f"Bearer {token}"

    def profile(self, **fields: Any) -> dict[str, Any]:
        """Personal details and sizes. Returns the body in centimetres that was worked out from them."""
        fields.setdefault("size_system", "UK")
        fields.setdefault("style_preferences", ["Casual", "Minimalist"])
        fields.setdefault("fits", ["Tops:Regular Fit", "Bottoms:Regular Fit"])
        self.call("POST", "/user/personal-info", json=fields)
        body: dict[str, Any] = self.call("GET", "/user/measurements")
        return body

    def selfie(self, path: str | Path) -> None:
        with Path(path).open("rb") as photo:
            self.call("POST", "/user/upload-image", data={"field": "faceshot"}, files={"image": photo})

    def _finish(self, started: dict[str, Any], name: str) -> Path:
        look = started["look"]["try_on_id"]

        def ended() -> Any:
            now = self.call("GET", f"/avatar/check_try_on_status/{look}")
            return None if now["status"] == "In Progress" else now

        done = self._wait(ended)
        if done["status"] == "Failed":
            raise SystemExit(f"The render failed: {done['error']}")
        return self._save(f"/avatar/get_try_on_avatar/{look}", name)

    def avatar(self) -> Path:
        return self._finish(self.call("POST", "/avatar/generate"), "avatar.png")

    def scan(self, path: str | Path) -> list[dict[str, Any]]:
        """One photo in, one described picture per garment out."""
        with Path(path).open("rb") as photo:
            found = self.call("POST", "/closet/scan_item", files={"file": photo})["items"]
        wanted = {g["id"] for g in found}

        def drawn() -> Any:
            closet = [g for g in self.call("POST", "/closet/fetch_closet", json={"limit": 200}) if g["id"] in wanted]
            return None if any(g["preview_status"] == "In Progress" for g in closet) else closet

        garments: list[dict[str, Any]] = self._wait(drawn)
        for g in garments:
            if g["preview_status"] == "Completed":
                g["picture"] = self._save(f"/closet/get_item_image/{g['id']}", f"garment-{g['id']}.png")
        return [g for g in garments if "picture" in g]

    def suggest(self, occasion: str = "Everyday", temperature_c: int | None = None) -> list[dict[str, Any]]:
        request = {"occasion": occasion, "temperature_c": temperature_c}
        options: list[dict[str, Any]] = self.call("POST", "/persona/recommendations/options", json=request)
        return options

    def try_on(self, item_ids: list[int], pose: str = "suggested") -> Path:
        started = self.call("POST", "/avatar/try_on", json={"item_ids": item_ids, "pose": pose})
        return self._finish(started, f"try-on-{pose}.png")

    def ask(self, message: str) -> str:
        return str(self.call("POST", "/persona/chat", json={"message": message, "mode": "default"})["reply"])


def board(pictures: list[tuple[str, Path]], target: Path, height: int = 640) -> Path:
    """All pictures in one row with a caption, ready for a README."""
    tiles = []
    for caption, path in pictures:
        image = Image.open(path).convert("RGBA")
        image = image.resize((max(1, image.width * height // image.height), height), Image.Resampling.LANCZOS)
        tile = Image.new("RGB", (image.width + 24, height + 56), "white")
        tile.paste(image, (12, 8), image)
        ImageDraw.Draw(tile).text((12, height + 20), caption, fill="black", font_size=22)
        tiles.append(tile)
    row = Image.new("RGB", (sum(t.width for t in tiles), height + 56), "white")
    x = 0
    for tile in tiles:
        row.paste(tile, (x, 0))
        x += tile.width
    row.save(target, quality=92)
    return target


def run(args: Any) -> None:
    demo = Demo(args.url, args.out)
    print("Models:", demo.call("GET", "/health-check")["models"])
    demo.sign_up()
    body = demo.profile(
        full_name=args.name, birthdate=args.birthdate, gender=args.gender, height_cm=args.height, weight_kg=args.weight,
        size_system=args.sizes, top_size=args.top, jacket_size=args.jacket, bottom_size=args.bottom, footwear_size=args.shoes,
    )  # fmt: skip
    print(f"Body: chest {body['chest_cm']:.0f}, waist {body['waist_cm']:.0f}, hips {body['hip_cm']:.0f} cm")
    demo.selfie(args.selfie)
    print("Drawing the avatar")
    pictures = [("Selfie", Path(args.selfie)), ("Avatar", demo.avatar())]
    for photo in args.photo:
        print(f"Finding the garments in {photo}")
        for g in demo.scan(photo):
            print(f"  {g['name']}: {g['description']}")
            pictures.append((g["name"][:28], g["picture"]))
    options = demo.suggest(args.occasion, args.temperature)
    if options:
        print(f"Suggestion, score {100 * options[0]['score']:.0f}: {options[0]['rationale']}")
        pictures.append(("Try-on", demo.try_on(options[0]["item_ids"], args.pose)))
    else:
        print("No complete outfit yet. An outfit needs a top and a bottom, or a dress.")
    print("Saved to", board(pictures, demo.out / "board.jpg").parent)
