import { Anchor, Button, Code, CopyButton, Group, Stack, Text, Title } from "@mantine/core";
import { useMutation, useQueryClient } from "@tanstack/react-query";
import { useState } from "react";
import { Link } from "react-router";
import { api } from "../api";
import { ConfirmModal, ErrorAlert, PageHeader, QueryView } from "../components";
import { useI18n } from "../i18n";
import { useSystem } from "./SystemPage";

/** The parts of the settings, in the order of the menu. */
export const SETTINGS = [
  "root-folders",
  "naming",
  "platforms",
  "metadata",
  "notifications",
  "access",
] as const;
export type SettingsSection = (typeof SETTINGS)[number];

const LABELS = {
  "root-folders": "settings_root_folders",
  naming: "settings_naming",
  platforms: "settings_platforms",
  metadata: "settings_metadata",
  notifications: "settings_notifications",
  access: "settings_access",
} as const;

export function settingsLabel(section: SettingsSection) {
  return LABELS[section];
}

export function SettingsOverview() {
  const { t } = useI18n();
  return (
    <Stack gap={24}>
      <PageHeader title={t("settings")} />
      <Stack gap={16} maw="64ch" component="ul" className="plain-list">
        {SETTINGS.map((section) => (
          <li key={section}>
            <Anchor component={Link} to={`/settings/${section}`} fw={500}>
              {t(settingsLabel(section))}
            </Anchor>
            <Text size="sm" c="dimmed">
              {t(`${settingsLabel(section)}_hint`)}
            </Text>
          </li>
        ))}
      </Stack>
    </Stack>
  );
}

export function AccessSettings() {
  const { t } = useI18n();
  const system = useSystem();
  return (
    <Stack gap={24}>
      <PageHeader title={t("settings_access")} />
      <QueryView query={system}>
        {(data) => <ApiKey exists={data.api_key} />}
      </QueryView>
    </Stack>
  );
}

function ApiKey({ exists }: { exists: boolean }) {
  const { t } = useI18n();
  const queryClient = useQueryClient();
  const [confirming, setConfirming] = useState<"create" | "delete" | null>(
    null,
  );
  const change = useMutation({
    mutationFn: async (action: "create" | "delete") =>
      action === "create"
        ? (await api.post<{ key: string }>("/system/api-key")).key
        : api.delete("/system/api-key").then(() => null),
    onSuccess: () => {
      setConfirming(null);
      return queryClient.invalidateQueries({ queryKey: ["system"] });
    },
  });
  return (
    <Stack gap={8} maw="64ch" align="flex-start">
      <Title order={3} size="h4">
        {t("apiKey")}
      </Title>
      <Text size="sm">
        {t("apiKeyHint")}{" "}
        <Anchor href="/api/docs" target="_blank" size="sm" underline="always">
          {t("apiDocs")}
        </Anchor>
      </Text>
      {change.data && (
        <>
          <Text size="sm" fw={500}>
            {t("apiKeyOnce")}
          </Text>
          <Group gap={8}>
            <Code style={{ overflowWrap: "anywhere" }}>{change.data}</Code>
            {window.isSecureContext && (
              <CopyButton value={change.data}>
                {({ copied, copy }) => (
                  <Button size="compact-sm" variant="default" onClick={copy}>
                    {t(copied ? "copied" : "copy")}
                  </Button>
                )}
              </CopyButton>
            )}
          </Group>
        </>
      )}
      <ErrorAlert error={confirming ? null : change.error} />
      <Group gap={8}>
        <Button
          size="xs"
          variant="default"
          loading={change.isPending && !confirming}
          onClick={() =>
            exists ? setConfirming("create") : change.mutate("create")
          }
        >
          {t(exists ? "apiKeyReplace" : "apiKeyCreate")}
        </Button>
        {exists && (
          <Button
            size="xs"
            variant="subtle"
            color="red"
            onClick={() => setConfirming("delete")}
          >
            {t("remove")}
          </Button>
        )}
      </Group>
      {confirming && (
        <ConfirmModal
          title={t(confirming === "create" ? "apiKeyReplace" : "apiKeyDelete")}
          text={t("confirmApiKey")}
          confirm={confirming === "create" ? t("apiKeyReplace") : undefined}
          error={change.error}
          loading={change.isPending}
          onConfirm={() => change.mutate(confirming)}
          onClose={() => setConfirming(null)}
        />
      )}
    </Stack>
  );
}
