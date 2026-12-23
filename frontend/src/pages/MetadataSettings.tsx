import {
  Anchor, Button, Checkbox, Collapse, Group, List, Modal, Paper, PasswordInput, Select, Stack,
  Text, TextInput, Title,
} from "@mantine/core";
import { useMutation, useQueryClient } from "@tanstack/react-query";
import { type ReactNode, useState } from "react";
import { api, type IgdbSettings, type IgdbTestResult, type TgdbSettings } from "../api";
import { ConfirmModal, ErrorAlert, Note, PageHeader, QueryView } from "../components";
import { useI18n } from "../i18n";
import { usePlatforms } from "./PlatformsPage";
import { CandidateCard, ConsoleLink, TgdbForumLink, useIgdb, useTgdb } from "./igdb";

/** The connections to IGDB and TheGamesDB. Both are optional. */
export function MetadataSettings() {
  const { t } = useI18n();
  const igdb = useIgdb();
  const tgdb = useTgdb();
  return (
    <Stack gap={24}>
      <PageHeader title={t("settings_metadata")} />
      <Stack gap={12}>
        <Title order={3} size="h4">
          IGDB
        </Title>
        <QueryView query={igdb}>
          {(settings) =>
            settings.configured ? (
              <Connected settings={settings} />
            ) : (
              <Introduction />
            )
          }
        </QueryView>
      </Stack>
      <Stack gap={12}>
        <Title order={3} size="h4">
          TheGamesDB
        </Title>
        <QueryView query={tgdb}>
          {(settings) =>
            settings.configured ? (
              <TgdbConnected settings={settings} />
            ) : (
              <TgdbIntroduction withIgdb={!!igdb.data?.configured} />
            )
          }
        </QueryView>
      </Stack>
    </Stack>
  );
}

function Introduction() {
  const { t } = useI18n();
  return (
    <Stack maw="64ch">
      <Text>{t("igdbIntro")}</Text>
      <IgdbGuide />
      <KeyForm />
      <Troubles />
    </Stack>
  );
}

/** Step by step to a key of one's own at Twitch. */
function IgdbGuide() {
  const { t } = useI18n();
  const link = (key: Parameters<typeof t>[0], anchor: ReactNode) => {
    const [before, after] = t(key, { link: "\n" }).split("\n");
    return (
      <>
        {before}
        {anchor}
        {after}
      </>
    );
  };
  return (
    <div>
      <Text fw={500} mb={4}>
        {t("igdbGuide")}
      </Text>
      <Text mb={8}>{t("igdbGuideWhy")}</Text>
      <List type="ordered" spacing={8}>
        <List.Item>
          {link(
            "igdbGuide1",
            <Anchor
              href="https://www.twitch.tv/settings/security"
              target="_blank"
              rel="noreferrer"
              underline="always"
            >
              {t("twitchSecurity")}
            </Anchor>,
          )}
        </List.Item>
        <List.Item>{link("igdbGuide2", <ConsoleLink />)}</List.Item>
        <List.Item>
          {t("igdbGuide3")}
          <List spacing={2} mt={4} withPadding>
            <List.Item>{t("igdbFormName")}</List.Item>
            <List.Item>{t("igdbFormRedirect")}</List.Item>
            <List.Item>{t("igdbFormCategory")}</List.Item>
            <List.Item>{t("igdbFormType")}</List.Item>
          </List>
        </List.Item>
        <List.Item>{t("igdbGuide4")}</List.Item>
        <List.Item>{t("igdbGuide5")}</List.Item>
      </List>
    </div>
  );
}

function Troubles() {
  const { t } = useI18n();
  return (
    <div>
      <Text fw={500} mb={4}>
        {t("igdbTrouble")}
      </Text>
      <List spacing={4}>
        <List.Item>{t("igdbTrouble1")}</List.Item>
        <List.Item>{t("igdbTrouble2")}</List.Item>
        <List.Item>{t("igdbTrouble3")}</List.Item>
      </List>
    </div>
  );
}

/** Log in afresh and look up one title, to see what the matching would do. */
function ConnectionTest() {
  const { t } = useI18n();
  const platforms = usePlatforms();
  const [title, setTitle] = useState("");
  const [platform, setPlatform] = useState<string | null>(null);
  const test = useMutation({
    mutationFn: () =>
      api.post<IgdbTestResult>("/settings/igdb/test", { title: title.trim(), platform }),
  });
  const result = test.data;
  return (
    <Stack gap={12}>
      <Title order={3} size="h4">
        {t("igdbTest")}
      </Title>
      <Text maw="64ch">{t("igdbTestIntro")}</Text>
      <form
        onSubmit={(event) => {
          event.preventDefault();
          test.mutate();
        }}
      >
        <Group align="flex-end" gap={12}>
          <TextInput
            label={t("title")}
            required
            maxLength={200}
            w={280}
            value={title}
            onChange={(event) => setTitle(event.currentTarget.value)}
          />
          <Select
            label={t("platformOptional")}
            clearable
            searchable
            w={220}
            data={(platforms.data ?? []).map((p) => ({ value: p.slug, label: p.name }))}
            value={platform}
            onChange={setPlatform}
          />
          <Button type="submit" variant="default" loading={test.isPending}>
            {t("runTest")}
          </Button>
        </Group>
      </form>
      <ErrorAlert error={test.error} />
      {result && !test.isPending && (
        <Stack gap={8}>
          <Note mark="available">{t("igdbTestOk")}</Note>
          {result.chosen === null && (
            <Text size="sm">
              {t(result.candidates.length ? "igdbTestUnsure" : "igdbTestNone")}
            </Text>
          )}
          {result.candidates.length > 0 && (
            <div className="candidates">
              {result.candidates.map((candidate) => (
                <CandidateCard key={candidate.id} candidate={candidate}>
                  {candidate.id === result.chosen && (
                    <Note mark="available">{t("igdbTestChosen")}</Note>
                  )}
                </CandidateCard>
              ))}
            </div>
          )}
        </Stack>
      )}
    </Stack>
  );
}

function KeyForm({
  settings,
  onSaved,
}: {
  settings?: IgdbSettings;
  onSaved?: () => void;
}) {
  const { t } = useI18n();
  const queryClient = useQueryClient();
  const [clientId, setClientId] = useState(settings?.client_id ?? "");
  const [secret, setSecret] = useState("");
  const save = useMutation({
    mutationFn: () =>
      api.put("/settings/igdb", {
        client_id: clientId,
        client_secret: secret.trim() || null,
        auto: settings?.auto ?? true,
      }),
    onSuccess: () => {
      onSaved?.();
      queryClient.invalidateQueries({ queryKey: ["tasks"] });
      return queryClient.invalidateQueries({ queryKey: ["igdb"] });
    },
  });
  return (
    <form
      onSubmit={(event) => {
        event.preventDefault();
        save.mutate();
      }}
    >
      <Stack maw={400}>
        <TextInput
          label={t("clientId")}
          required
          autoComplete="off"
          maxLength={200}
          value={clientId}
          onChange={(event) => setClientId(event.currentTarget.value)}
        />
        <PasswordInput
          label={t("clientSecret")}
          description={settings && t("secretKept")}
          required={!settings}
          autoComplete="off"
          maxLength={200}
          value={secret}
          onChange={(event) => setSecret(event.currentTarget.value)}
        />
        <ErrorAlert error={save.error} />
        <Group>
          <Button type="submit" loading={save.isPending}>
            {t(settings ? "save" : "connect")}
          </Button>
        </Group>
      </Stack>
    </form>
  );
}

function Connected({ settings }: { settings: IgdbSettings }) {
  const { t } = useI18n();
  const queryClient = useQueryClient();
  const [dialog, setDialog] = useState<"key" | "disconnect" | null>(null);
  const [guide, setGuide] = useState(false);
  const setAuto = useMutation({
    mutationFn: (auto: boolean) =>
      api.put("/settings/igdb", { client_id: settings.client_id, auto }),
    onSuccess: () => {
      queryClient.invalidateQueries({ queryKey: ["tasks"] });
      return queryClient.invalidateQueries({ queryKey: ["igdb"] });
    },
  });
  const disconnect = useMutation({
    mutationFn: () => api.delete("/settings/igdb"),
    onSuccess: () => queryClient.invalidateQueries({ queryKey: ["igdb"] }),
  });

  return (
    <>
      <Paper withBorder p="md">
        <Group justify="space-between">
          <Stack gap={8}>
            <Note mark="available">{t("connected")}</Note>
            <Checkbox
              label={t("autoLookup")}
              checked={settings.auto}
              disabled={setAuto.isPending}
              onChange={(event) => setAuto.mutate(event.currentTarget.checked)}
            />
          </Stack>
          <Group gap={8}>
            <Button
              size="xs"
              variant="default"
              onClick={() => setDialog("key")}
            >
              {t("changeKey")}
            </Button>
            <Button
              size="xs"
              variant="subtle"
              color="red"
              onClick={() => setDialog("disconnect")}
            >
              {t("disconnect")}
            </Button>
          </Group>
        </Group>
      </Paper>
      <ErrorAlert error={setAuto.error} />
      <div>
        <Anchor component="button" type="button" size="sm" onClick={() => setGuide(!guide)}>
          {t(guide ? "hideGuide" : "showGuide")}
        </Anchor>
        <Collapse in={guide}>
          <Stack maw="64ch" pt={12}>
            <IgdbGuide />
            <Troubles />
          </Stack>
        </Collapse>
      </div>
      <ConnectionTest />
      {dialog === "key" && (
        <Modal opened onClose={() => setDialog(null)} title={t("changeKey")}>
          <KeyForm settings={settings} onSaved={() => setDialog(null)} />
        </Modal>
      )}
      {dialog === "disconnect" && (
        <ConfirmModal
          title={t("disconnect")}
          text={t("confirmDisconnect")}
          error={disconnect.error}
          loading={disconnect.isPending}
          onConfirm={() => disconnect.mutate()}
          onClose={() => setDialog(null)}
        />
      )}
    </>
  );
}

function TgdbIntroduction({ withIgdb }: { withIgdb: boolean }) {
  const { t } = useI18n();
  const [before, after] = t("tgdbStep", { link: "\n" }).split("\n");
  return (
    <Stack maw="64ch">
      <Text>{t(withIgdb ? "tgdbIntroWithIgdb" : "tgdbIntro")}</Text>
      <Text>
        {before}
        <TgdbForumLink />
        {after}
      </Text>
      <TgdbKeyForm />
    </Stack>
  );
}

function TgdbKeyForm({
  settings,
  onSaved,
}: {
  settings?: TgdbSettings;
  onSaved?: () => void;
}) {
  const { t } = useI18n();
  const queryClient = useQueryClient();
  const [key, setKey] = useState("");
  const save = useMutation({
    mutationFn: () =>
      api.put("/settings/thegamesdb", {
        api_key: key.trim(),
        auto: settings?.auto ?? true,
      }),
    onSuccess: () => {
      onSaved?.();
      queryClient.invalidateQueries({ queryKey: ["tasks"] });
      queryClient.invalidateQueries({ queryKey: ["games"] });
      return queryClient.invalidateQueries({ queryKey: ["tgdb"] });
    },
  });
  return (
    <form
      onSubmit={(event) => {
        event.preventDefault();
        save.mutate();
      }}
    >
      <Stack maw={400}>
        <PasswordInput
          label={t("apiKey")}
          required
          autoComplete="off"
          maxLength={200}
          value={key}
          onChange={(event) => setKey(event.currentTarget.value)}
        />
        <ErrorAlert error={save.error} />
        <Group>
          <Button type="submit" loading={save.isPending}>
            {t(settings ? "save" : "connect")}
          </Button>
        </Group>
      </Stack>
    </form>
  );
}

function TgdbConnected({ settings }: { settings: TgdbSettings }) {
  const { t, formatNumber } = useI18n();
  const queryClient = useQueryClient();
  const [dialog, setDialog] = useState<"key" | "disconnect" | null>(null);
  const setAuto = useMutation({
    mutationFn: (auto: boolean) => api.put("/settings/thegamesdb", { auto }),
    onSuccess: () => {
      queryClient.invalidateQueries({ queryKey: ["tasks"] });
      return queryClient.invalidateQueries({ queryKey: ["tgdb"] });
    },
  });
  const disconnect = useMutation({
    mutationFn: () => api.delete("/settings/thegamesdb"),
    onSuccess: () => {
      queryClient.invalidateQueries({ queryKey: ["games"] });
      return queryClient.invalidateQueries({ queryKey: ["tgdb"] });
    },
  });
  return (
    <>
      <Paper withBorder p="md">
        <Group justify="space-between">
          <Stack gap={8}>
            <Note mark={settings.allowance === 0 ? "failed" : "available"}>
              {t("tgdbConnected")}
            </Note>
            {settings.allowance !== null && (
              <Text size="sm" c="dimmed" className="tabular">
                {t("tgdbAllowance", {
                  count: formatNumber(settings.allowance),
                })}
              </Text>
            )}
            <Checkbox
              label={t("autoLookup")}
              checked={settings.auto}
              disabled={setAuto.isPending}
              onChange={(event) => setAuto.mutate(event.currentTarget.checked)}
            />
          </Stack>
          <Group gap={8}>
            <Button
              size="xs"
              variant="default"
              onClick={() => setDialog("key")}
            >
              {t("changeKey")}
            </Button>
            <Button
              size="xs"
              variant="subtle"
              color="red"
              onClick={() => setDialog("disconnect")}
            >
              {t("disconnect")}
            </Button>
          </Group>
        </Group>
      </Paper>
      <ErrorAlert error={setAuto.error} />
      {dialog === "key" && (
        <Modal opened onClose={() => setDialog(null)} title={t("changeKey")}>
          <TgdbKeyForm settings={settings} onSaved={() => setDialog(null)} />
        </Modal>
      )}
      {dialog === "disconnect" && (
        <ConfirmModal
          title={t("disconnect")}
          text={t("confirmDisconnect")}
          error={disconnect.error}
          loading={disconnect.isPending}
          onConfirm={() => disconnect.mutate()}
          onClose={() => setDialog(null)}
        />
      )}
    </>
  );
}
