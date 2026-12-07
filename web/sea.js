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
        fighter: new Path2D("M-12 0 L-14 -5 L-11 -5 L-7 -2 L-2 -2 L1 -5 Q4 -7 6 -3 L10 -2 Q14 -1 13 1 L4 2 L-3 7 L-6 7 L-3 2 L-10 1 L-14 3 L-15 2 Z")
    };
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
                    ctx.scale(.23, .23);
                    ctx.fill(hull.fighter);
                    ctx.restore();
                }
                for (let x = -39; x <= 39; x += 8) line(x, -7, x + 3, -7, "#bcc9ca");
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
    function carrierFire(x, side, phase) {
        const p = (time / 6 + phase) % 1;
        if (p > .52) return;
        const endX = x + side * width * .09, endY = surface - height * .29;
        if (p < .3) {
            const u = p / .3, tail = Math.max(0, u - .095);
            const startY = surface - 7 * scale;
            line(x + (endX - x) * tail, startY + (endY - startY) * tail,
                x + (endX - x) * u, startY + (endY - startY) * u, "#a57952", 1.4 * scale);
        } else {
            const u = (p - .3) / .22;
            ctx.save();
            ctx.globalAlpha = .36 * (1 - u);
            for (let i = 0; i < 5; i++) {
                const angle = i * tau / 5, radius = (1 + 5 * u) * scale;
                ellipse(endX + radius * Math.cos(angle), endY + radius * Math.sin(angle),
                    (2 + 4 * u) * scale, (2 + 3 * u) * scale, "#667178");
            }
            ctx.restore();
        }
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
        ctx.scale(scale * .82, (aheadX >= x ? 1 : -1) * scale * .82);
        ctx.fillStyle = side === 1 ? "#293e48" : "#566167";
        ctx.fill(hull.fighter);
        line(-2, -2, 3, -3, "#bdcdd1");
        if (p > .42 && p < .83 && (time * 3.5 + p) % 1 < .44) {
            line(17, 0, 25, 0, "#9e7048", 1.5);
            line(31, 0, 37, 0, "#9e7048", 1.2);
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
        carrierFire(width * left + 46 * scale, 1, .67);
        carrierFire(width * (1 - right) - 46 * scale, -1, .18);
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
