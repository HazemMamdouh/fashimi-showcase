"""fashimi serve | worker | models | migrate | seed | trends | purge | create-admin | demo"""

import argparse
import getpass
import logging
import signal
import threading


def main() -> None:
    parser = argparse.ArgumentParser(prog="fashimi")
    commands = parser.add_subparsers(dest="command", required=True)
    serve = commands.add_parser("serve", help="migrate, then run the API (and a worker, unless disabled)")
    serve.add_argument("--host", default="127.0.0.1")
    serve.add_argument("--port", type=int, default=8000)
    serve.add_argument("--demo", action="store_true", help="also create the dashboard admin and its invented activity")
    commands.add_parser("worker", help="run only the job worker")
    commands.add_parser("models", help="download the open-source models (about 160 MB, once)")
    commands.add_parser("migrate", help="apply pending database migrations")
    commands.add_parser("seed", help="create the dashboard admin and invented activity")
    trends = commands.add_parser("trends", help="refresh the fashion trends")
    trends.add_argument("region")
    trends.add_argument("season")
    commands.add_parser("purge", help="delete accounts whose grace period is over; run daily")
    admin = commands.add_parser("create-admin", help="create a dashboard account")
    admin.add_argument("email")
    admin.add_argument("--role", default="Super Admin")
    demo = commands.add_parser("demo", help="walk one person through a running server and save every picture")
    demo.add_argument("--selfie", required=True, help="a photo of yourself")
    demo.add_argument("--photo", required=True, action="append", help="a photo of clothes; can be repeated")
    demo.add_argument("--name", required=True)
    demo.add_argument("--birthdate", required=True, help="YYYY-MM-DD; the app is for adults")
    demo.add_argument("--gender", required=True, choices=["female", "male", "other"])
    demo.add_argument("--height", required=True, type=float, help="cm")
    demo.add_argument("--weight", required=True, type=float, help="kg")
    demo.add_argument("--sizes", default="UK", choices=["UK", "EU", "US"])
    for size in ("top", "bottom", "shoes"):
        demo.add_argument(f"--{size}", required=True, help="size label")
    demo.add_argument("--jacket")
    demo.add_argument("--occasion", default="Everyday")
    demo.add_argument("--temperature", type=int)
    demo.add_argument("--pose", default="suggested")
    demo.add_argument("--url", default="http://localhost:8000")
    demo.add_argument("--out", default="results")
    args = parser.parse_args()
    logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(name)s: %(message)s")
    logging.getLogger("httpx").setLevel(logging.WARNING)

    if args.command == "demo":
        from .demo.run import run

        return run(args)

    from . import db

    if args.command in ("serve", "worker", "models"):
        from .recommender import weights

        weights.fetch_all()
    if args.command in ("serve", "migrate", "seed"):
        applied = db.migrate()
        print(f"{len(applied)} migrations applied" if applied else "Database is up to date")
    if args.command == "seed" or getattr(args, "demo", False):
        from .demo.seed import seed

        print(seed())
    if args.command == "serve":
        import uvicorn

        uvicorn.run("fashimi.main:create_app", factory=True, host=args.host, port=args.port, log_config=None)
    elif args.command == "worker":
        from .config import get_settings
        from .jobs import Worker
        from .services import avatar, closet, persona  # noqa: F401  (registers the handlers)

        done = threading.Event()
        for sig in (signal.SIGINT, signal.SIGTERM):
            signal.signal(sig, lambda *_: done.set())
        worker = Worker(get_settings().worker_threads)
        worker.start()
        logging.info("worker %s is ready", worker.name)
        done.wait()
        worker.stop()
    elif args.command == "trends":
        from .services.persona import refresh_trends

        print(f"{refresh_trends(args.region, args.season)} trends saved")
    elif args.command == "purge":
        from .services.users import purge_deleted_accounts

        print(f"{purge_deleted_accounts()} accounts deleted")
    elif args.command == "create-admin":
        from .security import hash_password, password_problem

        password = getpass.getpass("Password: ")
        if problem := password_problem(password, args.email):
            parser.error(problem)
        with db.transaction() as conn:
            conn.execute(
                "INSERT INTO admin_users (email, password_hash, role_name) VALUES (%s, %s, %s)",
                (args.email, hash_password(password), args.role),
            )
        print(f"{args.role} {args.email} created")


if __name__ == "__main__":
    main()
