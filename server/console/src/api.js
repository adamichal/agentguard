// All calls to the server (/api/v1/admin/*). The session token lives in sessionStorage: it ends when the tab closes.
const KEY = "agentguard_session";

export const getToken = () => sessionStorage.getItem(KEY);
export const setToken = (t) => (t ? sessionStorage.setItem(KEY, t) : sessionStorage.removeItem(KEY));

let onUnauthorized = () => {};
export const setUnauthorizedHandler = (fn) => (onUnauthorized = fn);

export class ApiError extends Error {
  constructor(status, message) {
    super(message);
    this.status = status;
  }
}

// FastAPI sends detail as a string, or (our 422 on events/policy) as a list of {loc, msg}
function messageOf(status, body) {
  const d = body && body.detail;
  if (typeof d === "string") return d;
  if (Array.isArray(d)) return d.map((e) => `${(e.loc || []).slice(1).join(".")}: ${e.msg}`).join("\n");
  return `שגיאה ${status}`;
}

async function call(method, path, body) {
  const headers = { "Content-Type": "application/json" };
  const token = getToken();
  if (token) headers.Authorization = `Bearer ${token}`;
  let res;
  try {
    res = await fetch(`/api/v1/admin${path}`, { method, headers, body: body === undefined ? undefined : JSON.stringify(body) });
  } catch {
    throw new ApiError(0, "אין חיבור לשרת");
  }
  if (res.status === 204) return null;
  const data = await res.json().catch(() => null);
  if (!res.ok) {
    if (res.status === 401 && path !== "/login") onUnauthorized();
    throw new ApiError(res.status, messageOf(res.status, data));
  }
  return data;
}

export const api = {
  login: (username, password, totp) => call("POST", "/login", { username, password, totp }),
  logout: () => call("POST", "/logout"),
  getPolicy: () => call("GET", "/policy"),
  savePolicy: (policy) => call("PUT", "/policy", policy),
  listCodes: () => call("GET", "/enroll-codes"),
  createCode: (valid_days) => call("POST", "/enroll-codes", { valid_days }),
  revokeCode: (id) => call("DELETE", `/enroll-codes/${id}`),
  listEmployees: () => call("GET", "/employees"),
  addEmployees: (employee_ids) => call("POST", "/employees", { employee_ids }),
  listDevices: () => call("GET", "/devices"),
  revokeDevice: (id) => call("POST", `/devices/${encodeURIComponent(id)}/revoke`),
  listEvents: (params) => {
    const q = new URLSearchParams(Object.entries(params).filter(([, v]) => v !== "" && v != null));
    return call("GET", `/events?${q}`);
  },
};
