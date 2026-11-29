/** Feature flags. The §7.3 WebSocket stays off until the backend serves /ws; SSE + polling are active. */
export const features = {
  websocket: import.meta.env.VITE_TMI_WS === "1",
};
