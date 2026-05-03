/**
 * Authentication Context
 * Manages user authentication state and provides auth-related functions
 */

import React, { createContext, useContext, useState, useEffect, type ReactNode } from 'react';
import { apiClient, type AuthResponse } from '../services/apiClient';
import { baleWebApp } from '../services/baleWebApp';

interface AuthContextType {
  isAuthenticated: boolean;
  isLoading: boolean;
  userId: string | null;
  baleUserId: string | null;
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

/**
 * Authentication Provider Component
 * Wraps the app and provides authentication state and functions
 */
export const AuthProvider: React.FC<AuthProviderProps> = ({ children }) => {
  const [isAuthenticated, setIsAuthenticated] = useState(false);
  const [isLoading, setIsLoading] = useState(true);
  const [userId, setUserId] = useState<string | null>(null);
  const [baleUserId, setBaleUserId] = useState<string | null>(null);
  const [username, setUsername] = useState<string | null>(null);
  const [firstName, setFirstName] = useState<string | null>(null);
  const [lastName, setLastName] = useState<string | null>(null);

  /**
   * Clear user data from state
   */
  const clearUserData = React.useCallback((): void => {
    setUserId(null);
    setBaleUserId(null);
    setUsername(null);
    setFirstName(null);
    setLastName(null);
  }, []);

  /**
   * Check if user is authenticated by validating stored token
   */
  const checkAuth = React.useCallback(async (): Promise<void> => {
    try {
      setIsLoading(true);
      const token = apiClient.getToken();
      
      if (!token) {
        setIsAuthenticated(false);
        return;
      }

      // Validate token with backend
      const result = await apiClient.validateToken();
      
      if (result.valid) {
        setIsAuthenticated(true);
        setUserId(result.user_id || null);
        // Note: We don't get full user info from validate endpoint
        // If needed, we could add a separate endpoint to fetch user profile
      } else {
        // Token is invalid, clear it
        apiClient.clearToken();
        setIsAuthenticated(false);
        clearUserData();
      }
    } catch (error) {
      console.error('Auth check failed:', error);
      apiClient.clearToken();
      setIsAuthenticated(false);
      clearUserData();
    } finally {
      setIsLoading(false);
    }
  }, [clearUserData]);

  // Check authentication status on mount
  useEffect(() => {
    checkAuth();
  }, [checkAuth]);

  /**
   * Login user by exchanging Bale InitData for JWT token
   */
  const login = React.useCallback(async (): Promise<void> => {
    try {
      setIsLoading(true);
      
      // Get InitData from Bale WebApp SDK
      const initData = baleWebApp.getInitData();
      
      if (!initData) {
        throw new Error('InitData در دسترس نیست');
      }

      // Exchange InitData for JWT token
      const response: AuthResponse = await apiClient.exchangeInitData(initData);
      
      // Store token
      apiClient.setToken(response.token);
      
      // Update state with user info
      setUserId(response.user_id);
      setBaleUserId(response.bale_user_id);
      setUsername(response.username || null);
      setFirstName(response.first_name || null);
      setLastName(response.last_name || null);
      setIsAuthenticated(true);
      
      console.log('Login successful', { userId: response.user_id });
    } catch (error) {
      console.error('Login failed:', error);
      clearUserData();
      throw error;
    } finally {
      setIsLoading(false);
    }
  }, [clearUserData]);

  /**
   * Logout user by revoking token and clearing state
   */
  const logout = React.useCallback(async (): Promise<void> => {
    try {
      setIsLoading(true);
      
      // Revoke token on backend
      await apiClient.revokeToken();
    } catch (error) {
      console.error('Logout error:', error);
      // Continue with logout even if revoke fails
    } finally {
      // Clear local state
      apiClient.clearToken();
      setIsAuthenticated(false);
      clearUserData();
      setIsLoading(false);
    }
  }, [clearUserData]);

  const value: AuthContextType = {
    isAuthenticated,
    isLoading,
    userId,
    baleUserId,
    username,
    firstName,
    lastName,
    login,
    logout,
    checkAuth,
  };

  return <AuthContext.Provider value={value}>{children}</AuthContext.Provider>;
};

/**
 * Hook to access authentication context
 * Must be used within AuthProvider
 */
export function useAuth(): AuthContextType {
  const context = useContext(AuthContext);
  if (!context) {
    throw new Error('useAuth must be used within AuthProvider');
  }
  return context;
}
