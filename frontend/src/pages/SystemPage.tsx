import { Stack, Text, Title } from "@mantine/core";
import { useQuery } from "@tanstack/react-query";
import { api, type SystemStatus } from "../api";
import { Note, PageHeader, QueryView } from "../components";
import { useI18n } from "../i18n";
import { Backups } from "./Backups";

export function useSystem() {
  return useQuery({
    queryKey: ["system"],
    queryFn: () => api.get<SystemStatus>("/system"),
    refetchInterval: 5 * 60 * 1000,
  });
}

export function SystemPage() {
  const { t } = useI18n();
  const system = useSystem();
  return (
    <Stack gap={24}>
      <PageHeader title={t("system")} count={system.data && `Version ${system.data.version}`} />
      <QueryView query={system}>
        {(data) => (
          <>
            <Stack gap={8}>
              <Title order={3} size="h4">
                {t("health")}
              </Title>
              {data.problems.length === 0 ? (
                <Note mark="available">{t("healthy")}</Note>
              ) : (
                data.problems.map((problem) => (
                  <div key={problem.code + problem.subject}>
                    <Note mark="failed">{t(`health_${problem.code}`)}</Note>
                    <Text className="path" c="dimmed" pl={16}>
                      {problem.subject}
                    </Text>
                  </div>
                ))
              )}
            </Stack>
            <Backups />
          </>
        )}
      </QueryView>
    </Stack>
  );
}
