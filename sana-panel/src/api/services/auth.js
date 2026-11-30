import apiClient from '../client';

export const authAPI = {
  login: async (username, password, rememberMe = false) => {
    const response = await apiClient.post('/auth/login/', { username, password, remember_me: rememberMe });
    return response.data;
  },

  refresh: async (refreshToken) => {
    const response = await apiClient.post('/auth/refresh/', { refresh: refreshToken });
    return response.data;
  },

  logout: async () => {
    const response = await apiClient.post('/auth/logout/');
    return response.data;
  },

  me: async () => {
    const response = await apiClient.get('/users/me/');
    return response.data;
  },

  updateProfile: async (profile) => {
    const response = await apiClient.patch('/users/me/', profile);
    return response.data;
  },

  changePassword: async (oldPassword, newPassword) => {
    const response = await apiClient.post('/users/change_password/', {
      old_password: oldPassword,
      new_password: newPassword,
    });
    return response.data;
  },
};
