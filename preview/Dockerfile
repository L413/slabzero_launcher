FROM python:3.12-bookworm

RUN apt-get update \
    && apt-get install -y --no-install-recommends \
        novnc python3-flask python3-pygame websockify x11-utils x11vnc xvfb \
    && rm -rf /var/lib/apt/lists/* \
    && ln -sf /usr/bin/python3 /usr/local/bin/python \
    && useradd --create-home --uid 10001 preview

COPY entrypoint.sh /usr/local/bin/slabzero-preview
COPY gamepad.js /usr/share/novnc/app/slabzero-gamepad.js
RUN chmod +x /usr/local/bin/slabzero-preview
RUN version="$(sha256sum /usr/share/novnc/app/slabzero-gamepad.js | cut -c1-16)" \
    && sed -i "/src=\"app\/ui.js\"/a\\    <script type=\"module\" src=\"app/slabzero-gamepad.js?v=${version}\"></script>" /usr/share/novnc/vnc.html

USER preview
ENV DISPLAY=:99 \
    SDL_AUDIODRIVER=dummy \
    SLABZERO_PREVIEW=1
WORKDIR /home/preview
ENTRYPOINT ["/usr/local/bin/slabzero-preview"]
