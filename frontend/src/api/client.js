import axios from "axios";

const TOKEN_KEY = "workflowx_access_token";
const ORG_ID_KEY = "workflowx_organization_id";

export function getStoredToken() {
  return localStorage.getItem(TOKEN_KEY) || "";
}

export function setStoredToken(token) {
  if (token) {
    localStorage.setItem(TOKEN_KEY, token);
  } else {
    localStorage.removeItem(TOKEN_KEY);
  }
}

export function getStoredOrganizationId() {
  return localStorage.getItem(ORG_ID_KEY) || "";
}

export function setStoredOrganizationId(orgId) {
  if (orgId) {
    localStorage.setItem(ORG_ID_KEY, orgId);
  } else {
    localStorage.removeItem(ORG_ID_KEY);
  }
}

const apiClient = axios.create({
  baseURL: "/api/v1",
  headers: {
    "Content-Type": "application/json",
  },
});

apiClient.interceptors.request.use((config) => {
  const token = getStoredToken();
  const orgId = getStoredOrganizationId();
  if (token) {
    config.headers.Authorization = `Bearer ${token}`;
  }
  if (orgId && !config.headers["X-Organization-ID"]) {
    config.headers["X-Organization-ID"] = orgId;
  }
  return config;
});

apiClient.interceptors.response.use(
  (response) => response,
  (error) => {
    if (error?.response?.status === 401) {
      setStoredToken("");
      window.dispatchEvent(new Event("workflowx:unauthorized"));
    }
    return Promise.reject(error);
  }
);

export function extractApiError(error, fallback = "Request failed.") {
  const detail = error?.response?.data?.detail;
  if (typeof detail === "string") return detail;
  if (Array.isArray(detail) && detail.length > 0) {
    return detail.map((item) => item?.msg || JSON.stringify(item)).join("; ");
  }
  return error?.message || fallback;
}

export default apiClient;
