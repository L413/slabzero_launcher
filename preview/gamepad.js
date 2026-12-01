import UI from "./ui.js";

const keys = {
    left: [0xff51, "ArrowLeft"],
    up: [0xff52, "ArrowUp"],
    right: [0xff53, "ArrowRight"],
    down: [0xff54, "ArrowDown"],
    confirm: [0xff0d, "Enter"],
    back: [0xff1b, "Escape"],
    extra: [0x78, "KeyX"],
    storage: [0x79, "KeyY"],
};
let pressed = new Set();
let activeRfb;

function releaseKeys() {
    if (activeRfb) {
        for (const key of pressed) {
            activeRfb.sendKey(...keys[key], false);
        }
    }
    pressed.clear();
}

document.addEventListener("visibilitychange", () => {
    if (document.hidden) releaseKeys();
});

function poll() {
    if (activeRfb !== UI.rfb) {
        releaseKeys();
        activeRfb = UI.rfb;
    }
    const next = new Set();
    if (activeRfb && !document.hidden) {
        for (const pad of navigator.getGamepads()) {
            if (!pad || pad.mapping !== "standard") continue;
            const button = (index) => pad.buttons[index]?.pressed;
            if (button(14) || pad.axes[0] < -0.55) next.add("left");
            if (button(15) || pad.axes[0] > 0.55) next.add("right");
            if (button(12) || pad.axes[1] < -0.55) next.add("up");
            if (button(13) || pad.axes[1] > 0.55) next.add("down");
            if (button(0)) next.add("confirm");
            if (button(1)) next.add("back");
            if (button(2)) next.add("extra");
            if (button(3)) next.add("storage");
        }
        for (const key of pressed) {
            if (!next.has(key)) activeRfb.sendKey(...keys[key], false);
        }
        for (const key of next) {
            if (!pressed.has(key)) activeRfb.sendKey(...keys[key], true);
        }
    }
    pressed = next;
    requestAnimationFrame(poll);
}

requestAnimationFrame(poll);
