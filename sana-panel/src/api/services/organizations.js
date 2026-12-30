import apiClient from '../client';

export const organizationsAPI = {
  list: async (params = {}) => {
    const response = await apiClient.get('/organizations/', { params });
    return response.data;
  },

  get: async (id) => {
    const response = await apiClient.get(`/organizations/${id}/`);
    return response.data;
  },

  create: async (data) => {
    const response = await apiClient.post('/organizations/', data);
    return response.data;
  },

  update: async (id, data) => {
    const response = await apiClient.put(`/organizations/${id}/`, data);
    return response.data;
  },

  patch: async (id, data) => {
    const response = await apiClient.patch(`/organizations/${id}/`, data);
    return response.data;
  },

  archive: async (id) => {
    const response = await apiClient.post(`/organizations/${id}/archive/`);
    return response.data;
  },

  restore: async (id) => {
    const response = await apiClient.post(`/organizations/${id}/restore/`);
    return response.data;
  },

  history: async (id, page = 1) => {
    const response = await apiClient.get(`/organizations/${id}/history/`, { params: { page } });
    return response.data;
  },

  setMapMatchingPermission: async (id, enabled) => {
    const response = await apiClient.post(`/organizations/${id}/map-matching-permission/`, { enabled });
    return response.data;
  },
};

export const branchesAPI = {
  list: async (params = {}) => {
    const response = await apiClient.get('/branches/', { params });
    return response.data;
  },

  get: async (id) => {
    const response = await apiClient.get(`/branches/${id}/`);
    return response.data;
  },

  create: async (data) => {
    const response = await apiClient.post('/branches/', data);
    return response.data;
  },

  update: async (id, data) => {
    const response = await apiClient.put(`/branches/${id}/`, data);
    return response.data;
  },

  patch: async (id, data) => {
    const response = await apiClient.patch(`/branches/${id}/`, data);
    return response.data;
  },

  archive: async (id) => {
    const response = await apiClient.post(`/branches/${id}/archive/`);
    return response.data;
  },

  restore: async (id) => {
    const response = await apiClient.post(`/branches/${id}/restore/`);
    return response.data;
  },

  history: async (id, page = 1) => {
    const response = await apiClient.get(`/branches/${id}/history/`, { params: { page } });
    return response.data;
  },
};
