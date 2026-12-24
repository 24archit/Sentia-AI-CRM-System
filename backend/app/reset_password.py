"""Print a one-time link to choose a new password: python -m app.reset_password PHONE_OR_EMAIL"""

import asyncio
import sys

from .api.auth import reset_link
from .db import session_scope
from .security import find_login
from .services.records import normalize_phone


async def main(login: str):
    async with session_scope(system=True) as db:
        user = await find_login(db, login.lower() if "@" in login else normalize_phone(login, "IN"))
        if user is None:
            sys.exit("No account with this phone or email")
        print(await reset_link(db, user))
        await db.commit()


if __name__ == "__main__":
    if len(sys.argv) != 2:
        sys.exit(__doc__)
    asyncio.run(main(sys.argv[1]))
