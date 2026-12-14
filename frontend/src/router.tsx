import type { ReactNode } from 'react';
import { Navigate, Route, Routes } from 'react-router-dom';
import LandingPage from './pages/LandingPage/LandingPage';
import AuthPage from './pages/AuthPage/AuthPage';
import MainPage from './pages/MainPage/MainPage';
import OutfitsPage from './pages/OutfitsPage/OutfitsPage';
import PlansPage from './pages/PlansPage/PlansPage';
import ProfilePage from './pages/ProfilePage/ProfilePage';
import SupportPage from './pages/SupportPage/SupportPage';
import OutfitGenerationPage from './pages/OutfitGenerationPage/OutfitGenerationPage';
import GenerationLoadingPage from './pages/GenerationLoadingPage/GenerationLoadingPage';
import GenerationResultsPage from './pages/GenerationResultsPage/GenerationResultsPage';
import FavoritesPage from './pages/FavoritesPage/FavoritesPage';
import FavoriteDetailPage from './pages/FavoritesPage/FavoriteDetailPage';
import BodyAdvicePage from './pages/BodyAdvicePage/BodyAdvicePage';
import { useAuth } from './features/auth/hooks/useAuth';
import SurveyPopup from './features/survey/components/SurveyPopup/SurveyPopup';
import SurveyEmailPage from './pages/SurveyEmailPage/SurveyEmailPage';
import { useSessionLifecycle } from './features/experiment-events/hooks/useSessionLifecycle';

interface IRouteProps {
  children: ReactNode;
}

function GuestRoute({ children }: IRouteProps) {
  const { isLoggedIn, isRegistrationInProgress } = useAuth();

  return isLoggedIn && !isRegistrationInProgress
    ? <Navigate to="/main" replace />
    : children;
}

function ProtectedRoute({ children }: IRouteProps) {
  const { isLoggedIn } = useAuth();
  useSessionLifecycle();

  return isLoggedIn
    ? <>
        {children}
        <SurveyPopup />
      </>
    : <Navigate to="/" replace />;
}

export function AppRouter() {
  const { accessToken } = useAuth();
  return (
    <Routes>
      <Route
        path="/"
        element={
          <GuestRoute>
            <LandingPage />
          </GuestRoute>
        }
      />

      <Route
        path="/auth"
        element={
          <GuestRoute>
            <AuthPage />
          </GuestRoute>
        }
      />

      <Route path="/survey" element={<SurveyEmailPage />} />
      <Route path="/body-advice" element={<BodyAdvicePage />} />

      <Route
        path="/main"
        element={
          <ProtectedRoute>
            <MainPage />
          </ProtectedRoute>
        }
      />

      <Route
        path="/outfits"
        element={
          <ProtectedRoute>
            <OutfitsPage />
          </ProtectedRoute>
        }
      />

      <Route
        path="/favorites"
        element={
          <ProtectedRoute>
            <FavoritesPage key={accessToken} />
          </ProtectedRoute>
        }
      />

      <Route
        path="/favorites/:outfitId"
        element={<ProtectedRoute><FavoriteDetailPage key={accessToken} /></ProtectedRoute>}
      />

      <Route
        path="/outfit-generation"
        element={
          <ProtectedRoute>
            <OutfitGenerationPage />
          </ProtectedRoute>
        }
      />

      <Route
        path="/outfit-generation/:generationId/loading"
        element={
          <ProtectedRoute>
            <GenerationLoadingPage />
          </ProtectedRoute>
        }
      />

      <Route
        path="/outfit-generation/:generationId/results"
        element={
          <ProtectedRoute>
            <GenerationResultsPage />
          </ProtectedRoute>
        }
      />

      <Route
        path="/profile"
        element={
          <ProtectedRoute>
            <ProfilePage />
          </ProtectedRoute>
        }
      />

      <Route
        path="/support"
        element={
          <ProtectedRoute>
            <SupportPage />
          </ProtectedRoute>
        }
      />

      <Route path="/plans" element={
        <ProtectedRoute><PlansPage /></ProtectedRoute>
      } />

      <Route path="*" element={<Navigate to="/" replace />} />
    </Routes>
  );
}
