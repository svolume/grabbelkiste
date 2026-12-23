import { Button, Center, Group, Paper, PasswordInput, Stack, Text, TextInput, Title } from "@mantine/core";
import { useMutation, useQueryClient } from "@tanstack/react-query";
import { useState } from "react";
import { api } from "../api";
import { ErrorAlert } from "../components";
import { useI18n } from "../i18n";

export function AuthPage({ setup }: { setup: boolean }) {
  const { t } = useI18n();
  const [username, setUsername] = useState("");
  const [password, setPassword] = useState("");
  const queryClient = useQueryClient();
  const submit = useMutation({
    mutationFn: () => api.post(setup ? "/auth/setup" : "/auth/login", { username, password }),
    onSuccess: () => queryClient.invalidateQueries(),
  });

  return (
    <Center mih="100vh" p="md">
      <Paper withBorder radius="lg" p={32} w="100%" maw={400}>
        <form
          onSubmit={(event) => {
            event.preventDefault();
            submit.mutate();
          }}
        >
          <Stack>
            <Group gap="sm" wrap="nowrap">
              <img src="/favicon.svg" alt="" width={40} height={40} />
              <Title order={1} size="h2">
                {setup ? t("setupTitle") : "Grabbelkiste"}
              </Title>
            </Group>
            {setup && <Text c="dimmed">{t("setupText")}</Text>}
            <TextInput
              label={t("username")}
              autoComplete="username"
              maxLength={64}
              required
              autoFocus
              value={username}
              onChange={(event) => setUsername(event.currentTarget.value)}
            />
            <PasswordInput
              label={t("password")}
              description={setup ? t("passwordHint") : undefined}
              autoComplete={setup ? "new-password" : "current-password"}
              minLength={setup ? 8 : undefined}
              maxLength={256}
              required
              value={password}
              onChange={(event) => setPassword(event.currentTarget.value)}
            />
            <ErrorAlert error={submit.error} />
            <Button type="submit" loading={submit.isPending}>
              {setup ? t("setupButton") : t("login")}
            </Button>
          </Stack>
        </form>
      </Paper>
    </Center>
  );
}
