// A shared demo link can select a temporary tunnel. The published site normally uses its configured API.
window.patrolApiBase = function () {
    const override = new URLSearchParams(window.location.search).get("api");
    const configured = override || window.PATROL_API_URL;
    if (!configured) {
        // GitHub Pages needs a separate host for the search API.
        if (window.location.hostname.endsWith(".github.io")) {
            throw new Error("The search server URL is missing.");
        }
        // When Docker serves the page locally, the search API shares its origin.
        return window.location.origin;
    }

    const server = new URL(configured);
    // Accept a bare HTTPS origin so every API route resolves under the same host.
    if (server.protocol !== "https:" || server.username || server.password ||
        server.pathname !== "/" || server.search || server.hash) {
        throw new Error("The search server needs an HTTPS origin.");
    }
    return server.origin;
};
