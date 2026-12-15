################################################################################
#
# rpi-wifi-router
#
################################################################################

RPI_WIFI_ROUTER_VERSION = local
RPI_WIFI_ROUTER_REPO_DIR = $(abspath $(BR2_EXTERNAL_RPI_WIFI_ROUTER_PATH)/..)
RPI_WIFI_ROUTER_INSTALL_DIR = $(TARGET_DIR)/opt/rpi-wifi-router
RPI_WIFI_ROUTER_DEPENDENCIES = \
	python3 \
	python-jinja2 \
	python-jsonschema \
	python-fastapi \
	python-uvicorn \
	python-pydantic

define RPI_WIFI_ROUTER_INSTALL_TARGET_CMDS
	@if [ ! -f "$(RPI_WIFI_ROUTER_REPO_DIR)/webui/static/index.html" ]; then \
		echo "ERROR: webui/static/index.html not found. Build the frontend first (cd webui/frontend && npm ci && npm run build)." >&2; \
		exit 1; \
	fi
	rm -rf "$(RPI_WIFI_ROUTER_INSTALL_DIR)"
	install -d -m 0755 "$(RPI_WIFI_ROUTER_INSTALL_DIR)"
	install -d -m 0755 "$(RPI_WIFI_ROUTER_INSTALL_DIR)/config"
	install -d -m 0755 "$(RPI_WIFI_ROUTER_INSTALL_DIR)/templates"
	install -d -m 0755 "$(RPI_WIFI_ROUTER_INSTALL_DIR)/manager"
	install -d -m 0755 "$(RPI_WIFI_ROUTER_INSTALL_DIR)/webui"

	# Copy config defaults & schema (never copy local.json)
	install -m 0644 "$(RPI_WIFI_ROUTER_REPO_DIR)/config/default.json" \
		"$(RPI_WIFI_ROUTER_INSTALL_DIR)/config/default.json"
	install -m 0644 "$(RPI_WIFI_ROUTER_REPO_DIR)/config/schema.json" \
		"$(RPI_WIFI_ROUTER_INSTALL_DIR)/config/schema.json"

	# Copy Jinja2 service templates
	cp -a "$(RPI_WIFI_ROUTER_REPO_DIR)/templates/." "$(RPI_WIFI_ROUTER_INSTALL_DIR)/templates/"

	# Copy manager Python package (excluding bytecode caches)
	cp -a "$(RPI_WIFI_ROUTER_REPO_DIR)/manager/." "$(RPI_WIFI_ROUTER_INSTALL_DIR)/manager/"

	# Copy webui Python backend and built SPA static bundle (excluding frontend/ sources)
	find "$(RPI_WIFI_ROUTER_REPO_DIR)/webui" -mindepth 1 -maxdepth 1 \
		! -name "frontend" ! -name "__pycache__" \
		-exec cp -a {} "$(RPI_WIFI_ROUTER_INSTALL_DIR)/webui/" \;

	# Remove any __pycache__ / .pyc files copied from a developer working tree
	find "$(RPI_WIFI_ROUTER_INSTALL_DIR)" -type d -name "__pycache__" -exec rm -rf {} +
	find "$(RPI_WIFI_ROUTER_INSTALL_DIR)" -type f \( -name "*.pyc" -o -name "*.pyo" \) -delete

	# Ensure standard runtime directories expected by manager & services exist
	install -d -m 0755 "$(TARGET_DIR)/etc/dnsmasq.d"
	install -d -m 0755 "$(TARGET_DIR)/etc/hostapd"
	install -d -m 0755 "$(TARGET_DIR)/etc/NetworkManager/conf.d"
	install -d -m 0700 "$(TARGET_DIR)/etc/NetworkManager/system-connections"
	install -d -m 0755 "$(TARGET_DIR)/var/lib/misc"
endef

define RPI_WIFI_ROUTER_INSTALL_INIT_SYSTEMD
	install -d -m 0755 "$(TARGET_DIR)/usr/lib/systemd/system"
	# Adapt ExecStart to system Python (/usr/bin/python3) inside the firmware image
	# while keeping system/*.service intact for Raspberry Pi OS .venv deployments.
	sed 's|/opt/rpi-wifi-router/\.venv/bin/python|/usr/bin/python3|g' \
		"$(RPI_WIFI_ROUTER_REPO_DIR)/system/rpi-router-manager.service" \
		> "$(TARGET_DIR)/usr/lib/systemd/system/rpi-router-manager.service"
	chmod 0644 "$(TARGET_DIR)/usr/lib/systemd/system/rpi-router-manager.service"

	sed 's|/opt/rpi-wifi-router/\.venv/bin/python|/usr/bin/python3|g' \
		"$(RPI_WIFI_ROUTER_REPO_DIR)/system/rpi-router-webui.service" \
		> "$(TARGET_DIR)/usr/lib/systemd/system/rpi-router-webui.service"
	chmod 0644 "$(TARGET_DIR)/usr/lib/systemd/system/rpi-router-webui.service"

	install -d -m 0755 "$(TARGET_DIR)/etc/systemd/system/multi-user.target.wants"
	ln -sf /usr/lib/systemd/system/rpi-router-manager.service \
		"$(TARGET_DIR)/etc/systemd/system/multi-user.target.wants/rpi-router-manager.service"
	ln -sf /usr/lib/systemd/system/rpi-router-webui.service \
		"$(TARGET_DIR)/etc/systemd/system/multi-user.target.wants/rpi-router-webui.service"
endef

$(eval $(generic-package))
