import asyncio
import platform
import time
from collections.abc import Sequence
from functools import partial
from importlib.resources import as_file
from typing import TYPE_CHECKING

import httpx2
from desktop_notifier import Button, DesktopNotifier
from loguru import logger
from packaging.version import Version
from PySide6.QtCore import QObject, Slot

from __feature__ import snake_case, true_property  # isort:skip # noqa: F401

import libresvip
from libresvip.core.constants import PACKAGE_NAME, app_dir, res_dir
from libresvip.utils.release_asset import match_release_asset
from libresvip.utils.translation import gettext_lazy as _

from .application import app, event_loop
from .url_opener import open_path, open_url

if TYPE_CHECKING:
    from contextlib import AbstractContextManager
    from pathlib import Path


class Notifier(QObject):
    def __init__(self) -> None:
        super().__init__()
        self.request_timeout = 30
        self.notify_timeout = 5
        self.last_notify_time: float | None = None
        try:
            if platform.system() == "Darwin":
                from desktop_notifier.backends.macos_support import (
                    is_bundle,
                    macos_version,
                )

                if macos_version >= Version("10.14") and not is_bundle():
                    msg = "macOS app is not signed"
                    raise RuntimeError(msg)  # noqa: TRY301

            icon_path: AbstractContextManager[Path] = as_file(res_dir / "libresvip.ico")
            app.aboutToQuit.connect(lambda: icon_path.__exit__(None, None, None))
            self.notifier = DesktopNotifier(app_name=PACKAGE_NAME, app_icon=icon_path.__enter__())
        except Exception as e:
            logger.exception(e)
            self.notifier = None

    async def download_release(self, url: str, filename: str) -> None:
        app_dir.user_downloads_path.mkdir(parents=True, exist_ok=True)
        notify_id = None
        async with httpx2.AsyncClient(follow_redirects=True, verify=False) as client:
            try:
                await self.clear_all_messages_async()
                notify_id = await self.notify_async(
                    title=_("Downloading"),
                    message=_("Please wait..."),
                    send_timeout=self.request_timeout,
                )
                with (app_dir.user_downloads_path / filename).open("wb") as f:
                    async with client.stream("GET", url) as response:
                        response.raise_for_status()
                        async for chunk in response.aiter_bytes():
                            f.write(chunk)
                            f.flush()
                open_path(app_dir.user_downloads_path)
            except httpx2.HTTPError:
                await self.notify_async(
                    title=_("Error occurred while Downloading"),
                    message=_("Failed to download file {}. Please try again later.").format(
                        filename
                    ),
                    send_timeout=self.notify_timeout,
                )
            finally:
                if notify_id:
                    await self.clear_message_async(notify_id)

    async def _check_for_updates(self) -> None:
        failed = False
        logger.info("Checking for updates...")
        notify_id = None
        try:
            async with httpx2.AsyncClient(
                follow_redirects=True, timeout=self.request_timeout, verify=False
            ) as client:
                await self.clear_all_messages_async()
                notify_id = await self.notify_async(
                    title=_("Checking for Updates"),
                    message=_("Please wait..."),
                    send_timeout=self.notify_timeout,
                )
                resp = await client.get(
                    "https://api.github.com/repos/SoulMelody/LibreSVIP/releases/latest"
                )
                if resp.status_code == 200:
                    data = resp.json()
                    local_version = Version(libresvip.__version__)
                    remote_version = Version(data["tag_name"].removeprefix("v"))
                    if remote_version > local_version:
                        uname = platform.uname()
                        buttons = [
                            Button(
                                _("Open in Browser"),
                                partial(
                                    open_url,
                                    data["html_url"],
                                ),
                            )
                        ]
                        asset = match_release_asset(
                            data["assets"],
                            uname,
                            platform.python_compiler(),
                        )
                        if asset:
                            buttons.append(
                                Button(
                                    _("Download"),
                                    lambda: asyncio.create_task(
                                        self.download_release(
                                            asset["browser_download_url"],
                                            asset["name"],
                                        ),
                                    ),
                                ),
                            )
                        await self.notify_async(
                            title=_("Update Available"),
                            message=_("New version {} is available.").format(remote_version),
                            buttons=buttons,
                        )
                    else:
                        await self.notify_async(
                            title=_("No Updates"),
                            message=_("You are using the latest version {}.").format(local_version),
                        )
                else:
                    failed = True
        except httpx2.HTTPError as e:
            logger.warning("Failed to check for updates: {}", e)
            failed = True
        except Exception as e:
            logger.exception(e)
            failed = True
        finally:
            if notify_id:
                await self.clear_message_async(notify_id)
        if failed:
            await self.notify_async(
                title=_("Error occurred while Checking for Updates"),
                message=_("Failed to check for updates. Please try again later."),
                send_timeout=self.notify_timeout,
            )

    @Slot(result=None)
    def check_for_updates(self) -> None:
        logger.info("Update check requested")
        try:
            event_loop.create_task(self._check_for_updates())
        except RuntimeError as e:
            logger.warning("Failed to schedule update check: {}", e)

    async def notify_async(
        self,
        title: str,
        message: str,
        buttons: Sequence[Button] = (),
        send_timeout: int = -1,
    ) -> str | None:
        try:
            if self.notifier is None:
                logger.warning("Desktop notifier is not available")
                return None
            if self.last_notify_time is None:
                pass
            elif (elapsed := time.time() - self.last_notify_time) < 1:
                await asyncio.sleep(1 - elapsed)
            self.last_notify_time = time.time()
            notify_id = await self.notifier.send(
                title=title,
                message=message,
                buttons=buttons,
                timeout=send_timeout,
            )
        except Exception as e:
            logger.exception(e)
            return None
        logger.info("Notification sent: {} ({})", str(title), notify_id)
        return notify_id

    async def clear_all_messages_async(self) -> None:
        try:
            if len(await self.notifier.get_current_notifications()):
                await self.notifier.clear_all()
        except Exception as e:
            logger.exception(e)

    async def clear_message_async(self, identifier: str) -> None:
        try:
            await self.notifier.clear(identifier)
        except Exception as e:
            logger.exception(e)
