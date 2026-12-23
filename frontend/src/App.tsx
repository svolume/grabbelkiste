import { AppShell, Box, Burger, Button, Group, Loader, NavLink, NativeSelect, Title } from "@mantine/core";
import { useDisclosure } from "@mantine/hooks";
import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import { Bookmark, ChartNoAxesColumn, Copy, DatabaseZap, FolderInput, FolderTree, Layers, LibraryBig, ListChecks, Server, Settings, ShieldCheck, Trash2 } from "lucide-react";
import { Link, Navigate, Route, Routes, useLocation } from "react-router";
import { api, type AuthStatus } from "./api";
import { QueryView } from "./components";
import { useI18n, type Language } from "./i18n";
import { AuthPage } from "./pages/AuthPage";
import { CollectionsPage } from "./pages/CollectionsPage";
import { DuplicatesPage } from "./pages/DuplicatesPage";
import { GamePage } from "./pages/GamePage";
import { ImportPage } from "./pages/ImportPage";
import { LibraryPage } from "./pages/LibraryPage";
import { MetadataPage } from "./pages/MetadataPage";
import { MetadataSettings } from "./pages/MetadataSettings";
import { Notifications } from "./pages/Notifications";
import { NamingSettings, OrganizePage } from "./pages/OrganizePage";
import { PlatformsPage } from "./pages/PlatformsPage";
import { RootFoldersPage } from "./pages/RootFoldersPage";
import { AccessSettings, SETTINGS, SettingsOverview, settingsLabel } from "./pages/SettingsPage";
import { StatisticsPage } from "./pages/StatisticsPage";
import { SystemPage, useSystem } from "./pages/SystemPage";
import { TasksPage } from "./pages/TasksPage";
import { TrashPage } from "./pages/TrashPage";
import { VerifyPage } from "./pages/VerifyPage";
import { WishlistPage } from "./pages/WishlistPage";
import { isActive, useRefreshAfterTasks, useTasks } from "./tasks";

export function App() {
  const auth = useQuery({
    queryKey: ["auth"],
    queryFn: () => api.get<AuthStatus>("/auth/status"),
  });
  return (
    <QueryView query={auth}>
      {(status) =>
        status.authenticated ? (
          <Shell status={status} />
        ) : (
          <AuthPage key={String(status.setup_required)} setup={status.setup_required} />
        )
      }
    </QueryView>
  );
}

function Shell({ status }: { status: AuthStatus }) {
  const { t, language, setLanguage } = useI18n();
  const [menuOpen, menu] = useDisclosure();
  const { pathname } = useLocation();
  const queryClient = useQueryClient();
  const logout = useMutation({
    mutationFn: () => api.post("/auth/logout"),
    onSuccess: () => queryClient.resetQueries(),
  });
  const tasks = useTasks();
  useRefreshAfterTasks(tasks.data);
  const system = useSystem();
  const links = [
    { to: "/library", label: t("library"), icon: LibraryBig },
    { to: "/wishlist", label: t("wishlist"), icon: Bookmark },
    { to: "/collections", label: t("collections"), icon: Layers },
    { to: "/import", label: t("import"), icon: FolderInput },
    { to: "/organize", label: t("organize"), icon: FolderTree },
    { to: "/duplicates", label: t("duplicates"), icon: Copy },
    { to: "/verify", label: t("verify"), icon: ShieldCheck },
    { to: "/trash", label: t("trash"), icon: Trash2 },
    { to: "/metadata", label: t("metadata"), icon: DatabaseZap, groupStart: true },
    { to: "/statistics", label: t("statistics"), icon: ChartNoAxesColumn },
    {
      to: "/tasks",
      label: t("tasks"),
      icon: ListChecks,
      busy: tasks.data?.some(isActive),
    },
    { to: "/system", label: t("system"), icon: Server, alert: !!system.data?.problems.length },
    { to: "/settings", label: t("settings"), icon: Settings },
  ];
  const inSettings = pathname.startsWith("/settings");

  return (
    <AppShell
      header={{ height: 56 }}
      navbar={{ width: 240, breakpoint: "sm", collapsed: { mobile: !menuOpen } }}
      padding={{ base: "md", sm: 24 }}
    >
      <AppShell.Header className="shell-header">
        <Group h="100%" px="md" justify="space-between" wrap="nowrap">
          <Group className="header-group" wrap="nowrap">
            <Burger opened={menuOpen} onClick={menu.toggle} hiddenFrom="sm" size="sm" aria-label="Menu" />
            <Box component="img" src="/favicon.svg" alt="" w={28} h={28} visibleFrom="sm" />
            <Title order={1} size={18}>
              Grabbelkiste
            </Title>
          </Group>
          <Group className="header-group" wrap="nowrap">
            <NativeSelect
              aria-label={t("language")}
              value={language}
              onChange={(event) => setLanguage(event.currentTarget.value as Language)}
              data={[
                { value: "de", label: "DE" },
                { value: "en", label: "EN" },
              ]}
            />
            {status.username && (
              <Button
                variant="default"
                px={{ base: 10, sm: "md" }}
                loading={logout.isPending}
                onClick={() => logout.mutate()}
              >
                {t("logout")}
              </Button>
            )}
          </Group>
        </Group>
      </AppShell.Header>
      <AppShell.Navbar p={12} className="shell-navbar">
        {links.map((link) => (
          <NavLink
            key={link.to}
            className="nav-link"
            data-group-start={link.groupStart || undefined}
            leftSection={<link.icon size={18} strokeWidth={1.5} aria-hidden />}
            component={Link}
            to={link.to}
            label={link.label}
            rightSection={
              link.busy ? (
                <Loader size="xs" aria-label={t("status_running")} />
              ) : (
                link.alert && (
                  <span
                    className="status-mark"
                    data-status="failed"
                    role="img"
                    aria-label={t("needsAttention")}
                  />
                )
              )
            }
            active={link.to === "/settings" ? pathname === link.to : pathname.startsWith(link.to)}
            // The settings open their own list below; the menu stays open for it.
            onClick={link.to === "/settings" ? undefined : menu.close}
          />
        ))}
        {inSettings &&
          SETTINGS.map((section) => (
            <NavLink
              key={section}
              className="nav-link nav-sub"
              component={Link}
              to={`/settings/${section}`}
              label={t(settingsLabel(section))}
              active={pathname === `/settings/${section}`}
              onClick={menu.close}
            />
          ))}
      </AppShell.Navbar>
      <AppShell.Main>
        <Routes>
          <Route path="/library" element={<LibraryPage />} />
          <Route path="/library/:id" element={<GamePage />} />
          <Route path="/wishlist" element={<WishlistPage />} />
          <Route path="/collections" element={<CollectionsPage />} />
          <Route path="/statistics" element={<StatisticsPage />} />
          <Route path="/import" element={<ImportPage />} />
          <Route path="/organize" element={<OrganizePage />} />
          <Route path="/duplicates" element={<DuplicatesPage />} />
          <Route path="/verify" element={<VerifyPage />} />
          <Route path="/system" element={<SystemPage />} />
          <Route path="/trash" element={<TrashPage />} />
          <Route path="/tasks" element={<TasksPage />} />
          <Route path="/metadata" element={<MetadataPage />} />
          <Route path="/settings" element={<SettingsOverview />} />
          <Route path="/settings/root-folders" element={<RootFoldersPage />} />
          <Route path="/settings/naming" element={<NamingSettings />} />
          <Route path="/settings/platforms" element={<PlatformsPage />} />
          <Route path="/settings/metadata" element={<MetadataSettings />} />
          <Route path="/settings/notifications" element={<Notifications />} />
          <Route path="/settings/access" element={<AccessSettings />} />
          {/* addresses from before there were settings */}
          <Route path="/root-folders" element={<Navigate to="/settings/root-folders" replace />} />
          <Route path="/platforms" element={<Navigate to="/settings/platforms" replace />} />
          <Route path="*" element={<Navigate to="/library" replace />} />
        </Routes>
      </AppShell.Main>
    </AppShell>
  );
}
