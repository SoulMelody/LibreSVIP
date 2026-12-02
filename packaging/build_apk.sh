export LIBRESVIP_VERSION=`uv run --locked python -c 'import libresvip;print(libresvip.__version__)'`
export FLET_VERSION=`uv run --locked python -c 'import flet;print(flet.version.flet_version)'`
export FLET_BUILD_COMMAND_PATH=`uv run --locked python -c 'from flet_cli.commands import build_base;print(build_base.__file__)'`
export START_LINE_NUM=`awk "/# requirements/{print NR}" $FLET_BUILD_COMMAND_PATH`
export END_LINE_NUM=`awk "/# site-packages variable/{print NR;exit;}" $FLET_BUILD_COMMAND_PATH`
if [ -n "$START_LINE_NUM" ]; then
    sed -i $START_LINE_NUM','$END_LINE_NUM'd' $FLET_BUILD_COMMAND_PATH
fi
sed -i 's/dev_packages_configured/True/' $FLET_BUILD_COMMAND_PATH
sed -i 's/cleanup_packages = self.get_bool_setting/cleanup_packages = False and /' $FLET_BUILD_COMMAND_PATH
# flet_permission_handler's wheel ships no `flutter/` folder and no `flet-extension.toml`,
# so `flet build` never registers its Dart extension. Without it the client has no
# PermissionHandler service and every invoke times out after 10s. The pubspec override
# below only redirects an existing dependency, it does not add one, hence this injection.
sed -i 's/self.flutter_dependencies = {}/self.flutter_dependencies = {"flet_permission_handler": "any"}/' $FLET_BUILD_COMMAND_PATH
cp  ../libresvip/mobile/__main__.py main.py
mkdir -p assets
cat > pyproject.toml << EOF
[tool.flet.boot_screen]
name = "flet"

[tool.flet.boot_screen.flet]
spinner_size = 30
prepare_message = "Preparing the app for its first launch…"
startup_message = "Getting things ready…"

[tool.flet.flutter.pubspec.dependency_overrides]
flet = { git = { url = "https://github.com/flet-dev/flet.git", path = "packages/flet", ref = "v${FLET_VERSION}" } }
flet_notifications = { git = { url = "https://github.com/flet-dev/flet.git", path = "sdk/python/packages/flet-notifications/src/flutter/flet_notifications", ref = "v${FLET_VERSION}" } }
flet_permission_handler = { git = { url = "https://github.com/flet-dev/flet.git", path = "sdk/python/packages/flet-permission-handler/src/flutter/flet_permission_handler", ref = "v${FLET_VERSION}" } }

[tool.flet.android.permission]
"android.permission.READ_EXTERNAL_STORAGE" = true
"android.permission.WRITE_EXTERNAL_STORAGE" = true
"android.permission.MANAGE_EXTERNAL_STORAGE" = true
"android.permission.REQUEST_INSTALL_PACKAGES" = true

[tool.flet.android]
extract_packages = ["pypinyin", "jyutping"]
EOF
uv run --project .. flet build apk -v --yes --skip-flutter-doctor \
    --org org.soulmelody \
    --project LibreSVIP \
    --build-version $LIBRESVIP_VERSION \
    --split-per-abi
