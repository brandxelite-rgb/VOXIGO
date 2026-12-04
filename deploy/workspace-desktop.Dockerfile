# Optional operator-managed remote desktop. Build and pin the resulting digest.
FROM debian:bookworm-slim
RUN apt-get update && apt-get install -y --no-install-recommends \
    dbus-x11 novnc websockify xfce4-session xfce4-panel xfdesktop4 xfwm4 x11vnc xterm xvfb \
    && rm -rf /var/lib/apt/lists/* \
    && useradd --create-home --uid 10001 desktop
COPY --chmod=0755 deploy/workspace-desktop-start.sh /usr/local/bin/workspace-desktop
USER 10001:10001
ENV HOME=/home/desktop DISPLAY=:99
WORKDIR /home/desktop
EXPOSE 6080
ENTRYPOINT ["/usr/local/bin/workspace-desktop"]
