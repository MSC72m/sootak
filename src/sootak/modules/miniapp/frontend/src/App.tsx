/**
 * Main App Component
 * Sets up routing and authentication
 */

import React, { useEffect } from 'react';
import { BrowserRouter, Routes, Route, Navigate } from 'react-router-dom';
import { AuthProvider, useAuth } from './contexts/AuthContext';
import { baleWebApp } from './services/baleWebApp';
import { Layout } from './components/Layout';
import { LoadingSpinner } from './components/LoadingSpinner';
import { BalanceView } from './views/BalanceView';
import { UsageView } from './views/UsageView';
import { PlansView } from './views/PlansView';
import { TransactionView } from './views/TransactionView';
import { PurchaseView } from './views/PurchaseView';

/**
 * Login View - Handles initial authentication
 */
const LoginView: React.FC = () => {
  const { login, isLoading } = useAuth();
  const [error, setError] = React.useState<string | null>(null);

  const handleLogin = React.useCallback(async () => {
    try {
      await login();
    } catch (err) {
      const message = err instanceof Error ? err.message : 'خطا در احراز هویت';
      setError(message);
    }
  }, [login]);

  useEffect(() => {
    void handleLogin();
  }, [handleLogin]);

  if (isLoading) {
    return (
      <Layout showNavigation={false}>
        <LoadingSpinner message="در حال احراز هویت..." />
      </Layout>
    );
  }

  if (error) {
    return (
      <Layout showNavigation={false}>
        <div style={styles.errorContainer}>
          <p style={styles.errorIcon}>⚠️</p>
          <p style={styles.errorText}>{error}</p>
          <button onClick={handleLogin} style={styles.retryButton}>
            تلاش مجدد
          </button>
        </div>
      </Layout>
    );
  }

  return null;
};

/**
 * Protected Route - Requires authentication
 */
const ProtectedRoute: React.FC<{ children: React.ReactNode }> = ({ children }) => {
  const { isAuthenticated, isLoading } = useAuth();

  if (isLoading) {
    return (
      <Layout showNavigation={false}>
        <LoadingSpinner message="در حال بررسی احراز هویت..." />
      </Layout>
    );
  }

  if (!isAuthenticated) {
    return <Navigate to="/login" replace />;
  }

  return <>{children}</>;
};

/**
 * App Routes Component
 */
const AppRoutes: React.FC = () => {
  return (
    <Routes>
      <Route path="/login" element={<LoginView />} />
      
      <Route
        path="/balance"
        element={
          <ProtectedRoute>
            <Layout>
              <BalanceView />
            </Layout>
          </ProtectedRoute>
        }
      />
      
      <Route
        path="/usage"
        element={
          <ProtectedRoute>
            <Layout>
              <UsageView />
            </Layout>
          </ProtectedRoute>
        }
      />
      
      <Route
        path="/plans"
        element={
          <ProtectedRoute>
            <Layout>
              <PlansView />
            </Layout>
          </ProtectedRoute>
        }
      />
      
      <Route
        path="/transactions"
        element={
          <ProtectedRoute>
            <Layout>
              <TransactionView />
            </Layout>
          </ProtectedRoute>
        }
      />
      
      <Route
        path="/purchase"
        element={
          <ProtectedRoute>
            <Layout showNavigation={false}>
              <PurchaseView />
            </Layout>
          </ProtectedRoute>
        }
      />
      
      <Route path="/" element={<Navigate to="/balance" replace />} />
      <Route path="*" element={<Navigate to="/balance" replace />} />
    </Routes>
  );
};

/**
 * Main App Component
 */
const App: React.FC = () => {
  useEffect(() => {
    // Initialize Bale WebApp SDK
    baleWebApp.initialize();
  }, []);

  return (
    <BrowserRouter>
      <AuthProvider>
        <AppRoutes />
      </AuthProvider>
    </BrowserRouter>
  );
};

const styles: Record<string, React.CSSProperties> = {
  errorContainer: {
    backgroundColor: '#ffffff',
    borderRadius: '12px',
    boxShadow: '0 2px 8px rgba(0, 0, 0, 0.1)',
    padding: '3rem 1.5rem',
    textAlign: 'center',
  },
  errorIcon: {
    fontSize: '3rem',
    margin: '0 0 1rem 0',
  },
  errorText: {
    fontSize: '0.875rem',
    color: '#c33',
    margin: '0 0 2rem 0',
    lineHeight: 1.6,
  },
  retryButton: {
    backgroundColor: '#c33',
    color: 'white',
    border: 'none',
    borderRadius: '8px',
    padding: '0.75rem 2rem',
    fontSize: '0.875rem',
    fontWeight: 600,
    cursor: 'pointer',
    transition: 'background-color 0.2s',
  },
};

export default App;
