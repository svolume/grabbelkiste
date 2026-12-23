import {
  Button, Group, Modal, Select, Stack, Table, TagsInput, Text, TextInput,
} from "@mantine/core";
import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import { useState } from "react";
import { api, type Category, type Platform, type PlatformInput } from "../api";
import {
  ConfirmModal, ErrorAlert, ListTable, PageHeader, QueryView, SearchInput,
} from "../components";
import { useI18n } from "../i18n";

const CATEGORIES: Category[] = ["pc", "console", "retro"];

export function usePlatforms() {
  return useQuery({ queryKey: ["platforms"], queryFn: () => api.get<Platform[]>("/platforms") });
}

export function PlatformsPage() {
  const { t } = useI18n();
  const platforms = usePlatforms();
  const queryClient = useQueryClient();
  const [search, setSearch] = useState("");
  const [editing, setEditing] = useState<Platform | "new" | null>(null);
  const [removing, setRemoving] = useState<Platform | null>(null);
  const remove = useMutation({
    mutationFn: (id: number) => api.delete(`/platforms/${id}`),
    onSuccess: () => {
      setRemoving(null);
      return queryClient.invalidateQueries();
    },
  });

  const needle = search.trim().toLowerCase();
  const matches = (p: Platform) =>
    [p.name, p.slug, ...p.folder_aliases, ...p.extensions].some((s) =>
      s.toLowerCase().includes(needle),
    );

  return (
    <Stack gap={24}>
      <PageHeader title={t("platforms")}>
        <Button onClick={() => setEditing("new")}>{t("addPlatform")}</Button>
      </PageHeader>
      <div className="toolbar">
        <SearchInput value={search} onChange={setSearch} />
      </div>
      <QueryView query={platforms}>
        {(all) => {
          const shown = all.filter(matches);
          if (shown.length === 0) return <Text c="dimmed">{t("noPlatforms")}</Text>;
          return (
            <ListTable minWidth={760}>
              <Table.Thead>
                <Table.Tr>
                  <Table.Th>{t("name")}</Table.Th>
                  <Table.Th>{t("category")}</Table.Th>
                  <Table.Th>{t("folders")}</Table.Th>
                  <Table.Th>{t("extensions")}</Table.Th>
                  <Table.Th />
                </Table.Tr>
              </Table.Thead>
              <Table.Tbody>
                {shown.map((p) => (
                  <Table.Tr key={p.id}>
                    <Table.Td fw={500}>{p.name}</Table.Td>
                    <Table.Td data-label={t("category")}>{t(p.category)}</Table.Td>
                    <Table.Td className="path" data-label={t("folders")}>
                        {[p.slug, ...p.folder_aliases].join(", ")}</Table.Td>
                    <Table.Td className="path" data-label={t("extensions")}>
                        {p.extensions.join(" ")}</Table.Td>
                    <Table.Td className="list-actions">
                      <Group gap={4} justify="flex-end" wrap="nowrap">
                        {!p.builtin && (
                          <Button
                            size="compact-sm"
                            variant="subtle"
                            color="gray"
                            onClick={() => {
                              remove.reset();
                              setRemoving(p);
                            }}
                          >
                            {t("remove")}
                          </Button>
                        )}
                        <Button
                            size="compact-sm"
                            variant="subtle"
                            color="gray"
                            onClick={() => setEditing(p)}
                          >
                          {t("edit")}
                        </Button>
                      </Group>
                    </Table.Td>
                  </Table.Tr>
                ))}
              </Table.Tbody>
            </ListTable>
          );
        }}
      </QueryView>
      {editing && (
        <PlatformModal
          platform={editing === "new" ? null : editing}
          onClose={() => setEditing(null)}
        />
      )}
      {removing && (
        <ConfirmModal
          title={removing.name}
          text={t("confirmRemovePlatform")}
          error={remove.error}
          loading={remove.isPending}
          onConfirm={() => remove.mutate(removing.id)}
          onClose={() => setRemoving(null)}
        />
      )}
    </Stack>
  );
}

function PlatformModal({ platform, onClose }: { platform: Platform | null; onClose: () => void }) {
  const { t } = useI18n();
  const queryClient = useQueryClient();
  const [slug, setSlug] = useState("");
  const [form, setForm] = useState<PlatformInput>({
    name: platform?.name ?? "",
    category: platform?.category ?? "retro",
    folder_aliases: platform?.folder_aliases ?? [],
    extensions: platform?.extensions ?? [],
  });
  const patch = (change: Partial<PlatformInput>) => setForm((old) => ({ ...old, ...change }));
  const save = useMutation({
    mutationFn: () =>
      platform
        ? api.put<Platform>(`/platforms/${platform.id}`, form)
        : api.post<Platform>("/platforms", { ...form, slug }),
    onSuccess: () => {
      onClose();
      return queryClient.invalidateQueries({ queryKey: ["platforms"] });
    },
  });

  return (
    <Modal opened onClose={onClose} title={t(platform ? "editPlatform" : "addPlatform")}>
      <form
        onSubmit={(event) => {
          event.preventDefault();
          save.mutate();
        }}
      >
        <Stack>
          <TextInput
            label={t("name")}
            required
            maxLength={128}
            data-autofocus
            value={form.name}
            onChange={(event) => patch({ name: event.currentTarget.value })}
          />
          {!platform && (
            <TextInput
              label={t("slug")}
              description={t("slugHint")}
              required
              maxLength={64}
              pattern="[a-z0-9][a-z0-9\-]*"
              value={slug}
              onChange={(event) => setSlug(event.currentTarget.value)}
            />
          )}
          <Select
            label={t("category")}
            allowDeselect={false}
            data={CATEGORIES.map((value) => ({ value, label: t(value) }))}
            value={form.category}
            onChange={(value) => value && patch({ category: value as Category })}
          />
          <TagsInput
            label={t("aliases")}
            description={t("aliasesHint")}
            value={form.folder_aliases}
            onChange={(folder_aliases) => patch({ folder_aliases })}
          />
          <TagsInput
            label={t("extensions")}
            description={t("extensionsHint")}
            value={form.extensions}
            onChange={(extensions) => patch({ extensions })}
          />
          <ErrorAlert error={save.error} />
          <Group justify="flex-end">
            <Button variant="default" onClick={onClose}>
              {t("cancel")}
            </Button>
            <Button type="submit" loading={save.isPending}>
              {t("save")}
            </Button>
          </Group>
        </Stack>
      </form>
    </Modal>
  );
}
