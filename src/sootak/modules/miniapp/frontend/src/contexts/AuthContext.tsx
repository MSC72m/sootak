import React, { createContext, useContext, useState, useEffect, useCallback, type ReactNode } from 'react';
import { apiClient, type AuthResponse } from '../services/apiClient';
import { webApp } from '../services/webApp';
import { mockUserData } from '../data/mockData';

/** Demo/mock auth is only allowed when explicitly opted in via env. */
const isDemoMode = import.meta.env.VITE_DEMO_MODE === 'true';

interface AuthContextType {
  isAuthenticated: boolean;
  isBackendAvailable: boolean;
  isDemo: boolean;
  isLoading: boolean;
  userId: string | null;
  baleUserId: string | null;
  provider: string | null;
  providerUserId: string | null;
  username: string | null;
  firstName: string | null;
  lastName: string | null;
  login: () => Promise<void>;
  logout: () => Promise<void>;
  checkAuth: () => Promise<void>;
}

const AuthContext = createContext<AuthContextType | undefined>(undefined);

interface AuthProviderProps {
  children: ReactNode;
}

export const AuthProvider: React.FC<AuthProviderProps> = ({ children }) => {
  const [isAuthenticated, setIsAuthenticated] = useState(false);
  const [isBackendAvailable, setIsBackendAvailable] = useState(false);
  const [isDemo, setIsDemo] = useState(false);
  const [isLoading, setIsLoading] = useState(true);
  const [userId, setUserId] = useState<string | null>(null);
  const [baleUserId, setBaleUserId] = useState<string | null>(null);
  const [provider, setProvider] = useState<string | null>(null);
  const [providerUserId, setProviderUserId] = useState<string | null>(null);
  const [username, setUsername] = useState<string | null>(null);
  const [firstName, setFirstName] = useState<string | null>(null);
  const [lastName, setLastName] = useState<string | null>(null);

  const clearUserData = useCallback((): void => {
    setUserId(null);
    setBaleUserId(null);
    setProvider(null);
    setProviderUserId(null);
    setUsername(null);
    setFirstName(null);
    setLastName(null);
  }, []);

  const setUnauthenticated = useCallback((): void => {
    setIsAuthenticated(false);
    setIsBackendAvailable(false);
    setIsDemo(false);
    clearUserData();
  }, [clearUserData]);

  const applyAuthResponse = useCallback((response: AuthResponse): void => {
    apiClient.setToken(response.token);
    setUserId(response.user_id);
    setBaleUserId(response.bale_user_id || response.provider_user_id || null);
    setProvider(response.provider || null);
    setProviderUserId(response.provider_user_id || response.bale_user_id || null);
    setUsername(response.username || null);
    setFirstName(response.first_name || null);
    setLastName(response.last_name || null);
    setIsAuthenticated(true);
    setIsBackendAvailable(true);
    setIsDemo(false);
  }, []);

  /** Demo auth — only reachable when VITE_DEMO_MODE==='true'. */
  const applyDemoAuth = useCallback((): void => {
    if (!isDemoMode) {
      setUnauthenticated();
      return;
    }
    setUserId(mockUserData.user_id);
    setBaleUserId(mockUserData.bale_user_id);
    setProvider('bale');
    setProviderUserId(mockUserData.bale_user_id);
    setUsername(mockUserData.username);
    setFirstName(mockUserData.first_name);
    setLastName(mockUserData.last_name);
    setIsAuthenticated(true);
    setIsBackendAvailable(false);
    setIsDemo(true);
  }, [setUnauthenticated]);

  const exchangeInitData = useCallback(async (): Promise<boolean> => {
    const initData = webApp.getInitData();
    if (!initData) {
      if (isDemoMode) {
        applyDemoAuth();
        return false;
      }
      setUnauthenticated();
      throw new Error('مینی‌اپ باید از داخل بله یا تلگرام باز شود. لطفاً از طریق پیام‌رسان وارد شوید.');
    }
    try {
      const response: AuthResponse = await apiClient.exchangeInitData(initData, webApp.getPlatform());
      applyAuthResponse(response);
      return true;
    } catch (err) {
      if (isDemoMode) {
        applyDemoAuth();
        return false;
      }
      setUnauthenticated();
      throw err instanceof Error ? err : new Error('خطا در احراز هویت');
    }
  }, [applyAuthResponse, applyDemoAuth, setUnauthenticated]);

  const login = useCallback(async (): Promise<void> => {
    try {
      setIsLoading(true);
      await exchangeInitData();
    } catch (error) {
      console.error('Login failed:', error);
      if (isDemoMode) {
        applyDemoAuth();
        return;
      }
      setUnauthenticated();
      throw error instanceof Error ? error : new Error('خطا در احراز هویت');
    } finally {
      setIsLoading(false);
    }
  }, [exchangeInitData, applyDemoAuth, setUnauthenticated]);

  const checkAuth = useCallback(async (): Promise<void> => {
    try {
      setIsLoading(true);
      const token = apiClient.getToken();

      if (token) {
        const result = await apiClient.validateToken();
        if (result.valid) {
          setIsAuthenticated(true);
          setIsBackendAvailable(true);
          setIsDemo(false);
          setUserId(result.user_id || null);
          if (result.provider) setProvider(result.provider);
          return;
        }
      }

      apiClient.clearToken();
      await exchangeInitData();
    } catch (error) {
      console.error('Auth check failed:', error);
      apiClient.clearToken();
      if (isDemoMode) {
        applyDemoAuth();
      } else {
        setUnauthenticated();
      }
    } finally {
      setIsLoading(false);
    }
  }, [exchangeInitData, applyDemoAuth, setUnauthenticated]);

  useEffect(() => {
    checkAuth();
  }, [checkAuth]);

  // apiClient dispatches this after a 401 (token cleared there).
  useEffect(() => {
    const handler = () => {
      setUnauthenticated();
      setIsLoading(false);
    };
    window.addEventListener('sootak:unauthorized', handler);
    return () => window.removeEventListener('sootak:unauthorized', handler);
  }, [setUnauthenticated]);

  const logout = useCallback(async (): Promise<void> => {
    try {
      setIsLoading(true);
      await apiClient.revokeToken();
    } catch (error) {
      console.error('Logout error:', error);
    } finally {
      apiClient.clearToken();
      setUnauthenticated();
      setIsLoading(false);
    }
  }, [setUnauthenticated]);

  const value: AuthContextType = {
    isAuthenticated,
    isBackendAvailable,
    isDemo,
    isLoading,
    userId,
    baleUserId,
    provider,
    providerUserId,
    username,
    firstName,
    lastName,
    login,
    logout,
    checkAuth,
  };

  return <AuthContext.Provider value={value}>{children}</AuthContext.Provider>;
};

export function useAuth(): AuthContextType {
  const context = useContext(AuthContext);
  if (!context) {
    throw new Error('useAuth must be used within AuthProvider');
  }
  return context;
}
