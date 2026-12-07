// Decorative side view. All silhouettes point right in their local coordinates.
(() => {
    const canvas = document.querySelector("canvas.sea");
    const ctx = canvas.getContext("2d");
    if (!ctx) return;
    const reduced = matchMedia("(prefers-reduced-motion: reduce)");
    const tau = Math.PI * 2;
    const hull = {
        carrier: new Path2D("M-59 -9 H59 L54 -5 L47 1 H-47 L-56 -3 Z M-58 -13 H60 V-10 H-58 Z M-20 -14 V-22 H-16 V-26 H-14 V-22 H-7 V-19 H-2 V-14 Z"),
        destroyer: new Path2D("M-42 -6 L-20 -6 L-17 -9 H44 L37 -1 Q5 4 -36 0 Z M-24 -7 L-22 -15 H-16 L-15 -7 Z M-11 -8 V-18 H-6 V-8 Z M0 -9 V-17 H6 V-21 H11 V-14 H15 V-9 Z M24 -9 V-12 H30 L33 -9 Z"),
        sub: new Path2D("M-39 -3 L-41 -10 L-37 -10 L-32 -5 Q-17 -9 8 -7 Q30 -7 41 -1 Q35 6 12 7 Q-15 9 -34 2 L-40 7 L-41 6 L-39 1 L-45 1 L-45 -1 Z M-6 -7 L-4 -14 H5 L8 -7 Z"),
    };
    const corsair = {
        body: new Path2D("M-22 0 L-22 -9 Q-19 -11 -17 -7 L-14 -2 L-6 -3 Q-5 -7 0 -7 L4 -4 L15 -4 Q18 -4 18 -2 V3 Q14 6 4 4 L-15 2 L-22 3 Z"),
        farWing: new Path2D("M-3 -1 L-8 -7 L-8 -14 L-5 -14 L0 -7 L5 -2 Z"),
        wing: new Path2D("M-5 1 L3 2 L2 7 L-7 15 Q-10 16 -11 13 L-4 6 Z"),
        canopy: new Path2D("M-6 -3 Q-5 -7 -1 -7 L2 -4 Z"),
        paint: "#274e68", shade: "#183a51", light: "#4a738d"
    };
    const zero = {
        body: new Path2D("M-22 0 Q-21 -11 -18 -10 Q-15 -10 -15 -3 L-7 -3 L-4 -6 Q0 -9 4 -5 L6 -3 H14 Q17 -3 17 -1 V3 Q12 5 5 4 L-15 2 L-21 3 Z"),
        farWing: new Path2D("M0 0 L-8 -12 Q-9 -15 -5 -14 Q-1 -12 6 -3 Z"),
        wing: new Path2D("M-4 1 L7 2 Q4 7 -7 14 Q-13 17 -12 13 Z"),
        canopy: new Path2D("M-7 -3 L-4 -6 Q0 -8 4 -4 L5 -3 Z"),
        paint: "#52655c", shade: "#354940", light: "#778879"
    };
    const star = new Path2D("M0 -2.7 L.7 -.8 L2.6 -.8 L1 .4 L1.6 2.4 L0 1.2 L-1.6 2.4 L-1 .4 L-2.6 -.8 L-.7 -.8 Z");
    let width, height, scale, surface, frame;
    let visible = false, time = 2, previous;

    function stroke(path, color, weight) {
        ctx.strokeStyle = color;
        ctx.lineWidth = weight;
        ctx.stroke(path);
    }
    function line(x, y, endX, endY, color, weight = 1) {
        const path = new Path2D();
        path.moveTo(x, y);
        path.lineTo(endX, endY);
        stroke(path, color, weight);
    }
    function ellipse(x, y, rx, ry, color) {
        ctx.beginPath();
        ctx.ellipse(x, y, rx, ry, 0, 0, tau);
        ctx.fillStyle = color;
        ctx.fill();
    }
    function aircraft(model, bank, propeller) {
        ctx.save();
        ctx.scale(1, bank);
        ctx.fillStyle = model.shade;
        ctx.fill(model.farWing);
        ctx.restore();
        ctx.fillStyle = model.paint;
        ctx.fill(model.body);
        ctx.fillStyle = "#c4d7db";
        ctx.fill(model.canopy);
        line(-2, -6, -1, -3, model.shade, .85);
        line(-20, 1, -13, 0, model.light, 1.2);
        line(13, -3, 13, 3, model.shade, 1.4);
        ctx.save();
        ctx.scale(1, bank);
        ctx.fillStyle = model.light;
        ctx.fill(model.wing);
        ctx.translate(-5, 8);
        if (model === corsair) {
            ellipse(0, 0, 3.1, 3.1, model.shade);
            ctx.fillStyle = "#f4f4e9";
            ctx.fill(star);
        } else {
            ellipse(0, 0, 2.8, 2.8, "#9d463e");
        }
        ctx.restore();
        const blade = 2 + 6 * Math.abs(Math.cos(propeller));
        ellipse(19, 0, 1.4, 8, "#859ba24d");
        line(18, -blade, 20, blade, "#394850", 1.2);
        ellipse(19, 0, 1.7, 1.4, "#a3adb0");
    }
    function waterline(y, amplitude, phase) {
        const path = new Path2D();
        for (let x = 0; x < width + 7; x += 6) {
            const offset = amplitude * (Math.sin(x * .042 + phase) + .45 * Math.sin(x * .085 - phase));
            if (!x) path.moveTo(x, y + offset);
            else path.lineTo(x, y + offset);
        }
        return path;
    }
    function background() {
        const sky = ctx.createLinearGradient(0, 0, 0, surface);
        sky.addColorStop(0, "#fbfcfc");
        sky.addColorStop(1, "#e9eff0");
        ctx.fillStyle = sky;
        ctx.fillRect(0, 0, width, surface + 4);
        for (let i = 0; i < 2; i++) {
            const ridge = waterline(surface - 4 + 3 * i, 2.3 - i, i * 3);
            ridge.lineTo(width + 6, surface + 4);
            ridge.lineTo(0, surface + 4);
            ctx.fillStyle = i ? "#bfced0" : "#d4dfe0";
            ctx.fill(ridge);
        }
        const water = ctx.createLinearGradient(0, surface, 0, height);
        water.addColorStop(0, "#b8cdd0");
        water.addColorStop(.38, "#8fa9b0");
        water.addColorStop(1, "#536f7a");
        const sea = waterline(surface, 1.5, time * .75);
        sea.lineTo(width + 7, height);
        sea.lineTo(0, height);
        ctx.fillStyle = water;
        ctx.fill(sea);
        // Soft bands of light shift just below the surface.
        ctx.save();
        ctx.clip(sea);
        const light = ctx.createLinearGradient(0, surface, 0, height);
        light.addColorStop(0, "#ffffff24");
        light.addColorStop(1, "#ffffff00");
        ctx.fillStyle = light;
        for (let i = -1; i < 8; i++) {
            const x = i * width / 6 + 8 * Math.sin(time * .2 + i);
            ctx.beginPath();
            ctx.moveTo(x, surface);
            ctx.lineTo(x + width * .047, surface);
            ctx.lineTo(x - width * .042, height);
            ctx.lineTo(x - width * .08, height);
            ctx.fill();
        }
        ctx.restore();
        for (let i = 0; i < 28; i++) {
            const x = (i * 113 + time * (2 + i % 3)) % width;
            const y = surface + 7 + ((i * 17) % (height - surface - 11));
            line(x, y, x + 4 + i % 10, y - 1, "#ffffff35");
        }
        stroke(waterline(surface + 1, 1.5, time * .75), "#f8faf9", 1.6);
        stroke(waterline(height - 4, 2, .8), "#455e69", 7);
    }
    // Mirror each vessel and its wake together when it sails left.
    function vessel(type, x, y, direction, size, color) {
        ctx.save();
        ctx.translate(x, y);
        ctx.scale(direction * size, size);
        ctx.fillStyle = color;
        ctx.fill(hull[type]);
        if (type === "sub") {
            line(3, -13, 3, -18, color, 1.5);
            line(3, -18, 6, -18, color, 1.5);
            line(-28, -4, 20, -4, "#bfd0d2", .85);
            for (let i = 0; i < 6; i++) {
                const p = (time * .46 + i / 6) % 1;
                ellipse(-45 - p * 29, -p * 6 + Math.sin(i + time) * 1.2, 1.35 - p, 1.35 - p, "#d9e4e5");
            }
        } else {
            const mast = type === "carrier" ? -15 : 6;
            line(mast, -18, mast, -29, color, 1.1);
            line(mast - 4, -25, mast + 4, -25, color);
            if (type === "carrier") {
                line(-51, -10, 51, -10, "#c8d2d4");
                for (const x of [-39, -29, 31]) {
                    ctx.save();
                    ctx.translate(x, -15);
                    ctx.scale(.20, .20);
                    aircraft(direction === 1 ? corsair : zero, .45, 0);
                    ctx.restore();
                }
                for (let x = -39; x <= 39; x += 8) line(x, -7, x + 3, -7, "#bcc9ca");
                const phase = direction === 1 ? .45 : 2.1;
                carrierGun(46, 1, phase);
                carrierGun(-48, -1, phase + 1.6);
            } else {
                line(29, -12, 38, -14, color, 1.5);
                line(-27, -9, -34, -11, color, 1.4);
                line(-3, -14, 5, -24, color, .8);
                line(6, -24, 16, -12, color, .8);
                line(4, -15, 11, -15, "#c4d0d1", 1.2);
            }
            const stern = type === "carrier" ? -54 : -38;
            line(stern + 10, 1, stern - 16, 2, "#f6f8f6", 1.4);
        }
        ctx.restore();
    }
    function splash(x, y, p, size) {
        if (p < 0 || p > 1) return;
        ctx.save();
        ctx.globalAlpha = 1 - p;
        for (let i = -2; i <= 2; i++) {
            line(x + i, y, x + i * 6 * p * size, y - (21 - Math.abs(i) * 5) * Math.sin(Math.PI * p) * size, "#fbfaf1", 2 * size);
        }
        ctx.restore();
    }
    function shell(from, to, y, phase) {
        const p = (time / 5.4 + phase) % 1;
        if (p < .62) {
            const u = p / .62, tail = Math.max(0, u - .045);
            const arc = v => y - 4 * v * (1 - v) * height * .19;
            line(from + (to - from) * tail, arc(tail), from + (to - from) * u, arc(u), "#926745", 1.8 * scale);
        } else {
            splash(to, surface, (p - .62) / .38, scale);
        }
    }
    // Each painted burst starts at its mount and ends in a small cloud above it.
    function carrierGun(x, facing, phase) {
        const beat = (time + phase) % 4.8;
        const angle = -.91 + .11 * Math.sin(time * .72 + phase);
        ctx.save();
        ctx.translate(x, -10);
        ctx.scale(facing, 1);
        ellipse(0, 0, 4.5, 3, "#25343a");
        ctx.rotate(angle);
        const recoil = beat < .18 ? 1.4 * (1 - beat / .18) : 0;
        const tip = 11 - recoil;
        line(0, -1, tip, -1, "#263940", 2);
        line(0, 1.4, tip - 1, 1.4, "#45565b", 1.6);
        if (beat < .18) {
            ellipse(tip + 2, 0, 3.8, 1.8, "#e5b46c");
        }
        // Stagger the strokes in one burst so the tracer gaps remain visible.
        for (let i = 0; i < 3; i++) {
            const t = (beat - i * .22) / .95;
            if (t < 0 || t > 1) continue;
            const end = 11 + 61 * t;
            line(Math.max(11, end - 7), 0, end, 0, "#aa713d", 1.8);
        }
        const puff = (beat - 1) / 1.15;
        if (puff >= 0 && puff < 1) {
            ctx.globalAlpha = .56 * (1 - puff);
            for (let i = 0; i < 5; i++) {
                const a = i * tau / 5;
                const spread = 2 + 5 * puff;
                ellipse(72 + spread * Math.cos(a), spread * Math.sin(a), 2.5 + 3 * puff, 2 + 3 * puff, "#627077");
            }
        }
        ctx.restore();
    }
    // Flight starts on the deck. The direction follows the curve through each turn.
    function flight(p) {
        if (p < .38) {
            const u = p / .38;
            return [.14 + .32 * u, .49 - .34 * u * u];
        }
        const a = (p - .38) / .62 * tau;
        return [.46 + .18 * Math.sin(a) + .63 * (p - .38) + 6 * Math.max(0, p - .81) ** 2, .15 + .15 * (1 - Math.cos(a)) - .048 * Math.sin(a)];
    }
    function fighter(p, side, deck) {
        function position(u) {
            const [x, y] = flight(u);
            const offset = (deck - .16) * Math.max(0, 1 - u / .38);
            return [(side === 1 ? x + offset : 1 - x - offset) * width,
                y * height + (surface - 15 * scale - .49 * height) * Math.max(0, 1 - u / .38)
                + (side === -1 ? 8 * scale * Math.sin(u * Math.PI) : 0)];
        }
        const [x, y] = position(p), [aheadX, aheadY] = position(p + .001);
        const heading = Math.atan2(aheadY - y, aheadX - x);
        ctx.save();
        ctx.translate(x, y);
        ctx.rotate(heading);
        const size = Math.max(.73, scale * .96);
        ctx.scale(size, (aheadX >= x ? 1 : -1) * size);
        aircraft(side === 1 ? corsair : zero, .74 + .24 * Math.sin(p * tau * 2), time * 16 + side);
        if (p > .42 && p < .83 && (time * 3.5 + p) % 1 < .44) {
            line(23, 0, 30, 0, "#9e7048", 1.5);
            line(35, 0, 42, 0, "#9e7048", 1.2);
        }
        ctx.restore();
        const release = .47;
        const fall = (p - release) / .14;
        if (fall >= 0 && fall < 1.35) {
            const [startX, startY] = position(release);
            const endX = startX + side * width * .032;
            if (fall < 1) {
                const bx = startX + (endX - startX) * fall;
                const by = startY + (surface - startY) * fall * fall;
                ellipse(bx, by, 1.9 * scale, 3.4 * scale, "#3f494a");
            } else splash(endX, surface, (fall - 1) / .35, scale);
        }
    }
    function draw() {
        background();
        const sway = Math.sin(time * .11) * .022;
        const left = .16 + sway, right = .16 - sway;
        vessel("carrier", width * left, surface, 1, scale, "#364b54");
        vessel("carrier", width * (1 - right), surface - 1, -1, scale, "#4b575b");
        vessel("destroyer", width * (.34 + sway), surface + 3, 1, scale * .9, "#293e48");
        vessel("destroyer", width * (.66 + sway), surface + 3, -1, scale * .9, "#4c5a60");
        shell(width * (.34 + sway) + 32 * scale, width * (.69 + sway), surface - 9 * scale, 0);
        shell(width * (.66 + sway) - 32 * scale, width * (.30 + sway), surface - 9 * scale, .49);
        for (const offset of [0, .5]) {
            fighter((time / 15 + offset) % 1, 1, left);
            fighter((time / 15 + offset + .12) % 1, -1, right);
        }
        const margin = 80 * scale, span = width + margin * 2;
        vessel("sub", ((time / 47 + .20) % 1) * span - margin, height * .73, 1, scale, "#2e454f");
        vessel("sub", width + margin - ((time / 59 + .26) % 1) * span, height * .88, -1, scale * .82, "#354c56");
    }
    function resize() {
        width = canvas.clientWidth;
        height = canvas.clientHeight;
        if (!width || !height) return;
        const ratio = Math.min(devicePixelRatio || 1, 2);
        canvas.width = Math.round(width * ratio);
        canvas.height = Math.round(height * ratio);
        ctx.setTransform(ratio, 0, 0, ratio, 0, 0);
        scale = Math.min(width / 570, height / 185, 1.18);
        surface = height * .55;
        draw();
    }
    function tick(now) {
        if (previous != null) time += Math.min((now - previous) / 1000, .1);
        previous = now;
        draw();
        frame = requestAnimationFrame(tick);
    }
    function playback() {
        cancelAnimationFrame(frame);
        previous = null;
        if (visible && !document.hidden && !reduced.matches) frame = requestAnimationFrame(tick);
    }
    new ResizeObserver(resize).observe(canvas);
    new IntersectionObserver(([entry]) => {
        visible = entry.isIntersecting;
        playback();
    }).observe(canvas);
    reduced.addEventListener("change", playback);
    document.addEventListener("visibilitychange", playback);
    resize();
})();
