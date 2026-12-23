import { Anchor, Button, Checkbox, Group, Stack, Text, TextInput } from "@mantine/core";
import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import { useState } from "react";
import { api, type NotificationEvent, type NotificationSettings } from "../api";
import { ErrorAlert, PageHeader, QueryView } from "../components";
import { useI18n } from "../i18n";

const EVENTS: NotificationEvent[] = ["inbox", "problem", "task"];

export function Notifications() {
  const { t } = useI18n();
  const settings = useQuery({
    queryKey: ["notifications"],
    queryFn: () => api.get<NotificationSettings>("/settings/notifications"),
  });
  return (
    <Stack gap={24}>
      <PageHeader title={t("notifications")} />
      <Stack gap={8} maw="64ch" align="flex-start">
        <Text size="sm">
          {t("notificationsHint")}{" "}
          <Anchor
            href="https://appriseit.com/services/"
            target="_blank"
            rel="noreferrer"
            size="sm"
          >
            {t("notificationServices")}
          </Anchor>
        </Text>
        <QueryView query={settings}>{(data) => <Targets data={data} />}</QueryView>
      </Stack>
    </Stack>
  );
}

function Targets({ data }: { data: NotificationSettings }) {
  const { t, language } = useI18n();
  const queryClient = useQueryClient();
  const [url, setUrl] = useState("");
  const refresh = () => {
    queryClient.invalidateQueries({ queryKey: ["system"] });
    return queryClient.invalidateQueries({ queryKey: ["notifications"] });
  };
  const add = useMutation({
    mutationFn: () => api.post("/settings/notifications/targets", { url, language }),
    onSuccess: () => {
      setUrl("");
      return refresh();
    },
  });
  const remove = useMutation({
    mutationFn: (id: string) => api.delete(`/settings/notifications/targets/${id}`),
    onSuccess: refresh,
  });
  const test = useMutation({
    mutationFn: (id: string) => api.post(`/settings/notifications/targets/${id}/test`),
    onSuccess: refresh,
  });
  const setEvents = useMutation({
    mutationFn: (events: NotificationEvent[]) =>
      api.put("/settings/notifications", { events, language }),
    onSuccess: refresh,
  });

  return (
    <Stack w="100%" mt={4}>
      {data.targets.map((target) => (
        <div key={target.id}>
          <Group justify="space-between" gap="4px 16px">
            <div>
              <Text size="sm" fw={500}>
                {target.service}
              </Text>
              <span className="path">{target.address}</span>
            </div>
            <Group gap={4}>
              <Button
                size="compact-sm"
                variant="subtle"
                color="gray"
                loading={test.isPending && test.variables === target.id}
                onClick={() => test.mutate(target.id)}
              >
                {t("sendTest")}
              </Button>
              <Button
                size="compact-sm"
                variant="subtle"
                color="gray"
                disabled={remove.isPending}
                onClick={() => remove.mutate(target.id)}
              >
                {t("remove")}
              </Button>
            </Group>
          </Group>
          {test.variables === target.id && test.isSuccess && (
            <Text size="sm" c="var(--ga-have)" role="status">
              {t("testSent")}
            </Text>
          )}
          {test.variables === target.id && <ErrorAlert error={test.error} />}
        </div>
      ))}
      <form
        onSubmit={(event) => {
          event.preventDefault();
          add.mutate();
        }}
      >
        <Group align="flex-end" gap={8}>
          <TextInput
            flex="1 1 240px"
            label={t("notificationAddress")}
            placeholder="ntfy://…"
            autoComplete="off"
            maxLength={2000}
            value={url}
            onChange={(event) => setUrl(event.currentTarget.value)}
          />
          <Button type="submit" variant="default" loading={add.isPending} disabled={!url.trim()}>
            {t("add")}
          </Button>
        </Group>
      </form>
      <ErrorAlert error={add.error ?? remove.error ?? setEvents.error} />
      {data.targets.length > 0 && (
        <Checkbox.Group
          label={t("notifyAbout")}
          value={data.events}
          onChange={(events) => setEvents.mutate(events as NotificationEvent[])}
        >
          <Stack gap={8} mt={8}>
            {EVENTS.map((event) => (
              <Checkbox
                key={event}
                value={event}
                disabled={setEvents.isPending}
                label={t(`event_${event}`)}
              />
            ))}
          </Stack>
        </Checkbox.Group>
      )}
    </Stack>
  );
}
