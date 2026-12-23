import {
  ActionIcon, Anchor, Autocomplete, Button, Group, Menu, Modal, Stack, Table, TagsInput, Text,
  TextInput,
} from "@mantine/core";
import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import { Ellipsis } from "lucide-react";
import { useState } from "react";
import { Link } from "react-router";
import { api, type Collection } from "../api";
import { ConfirmModal, ErrorAlert, ListTable, PageHeader, QueryView } from "../components";
import { useI18n } from "../i18n";

export const collectionLink = (name: string) => `/library?collection=${encodeURIComponent(name)}`;

export function useCollections() {
  return useQuery({
    queryKey: ["games", "collections"],
    queryFn: () => api.get<Collection[]>("/collections"),
  });
}

export function CollectionsPage() {
  const { t, formatNumber } = useI18n();
  const collections = useCollections();
  const queryClient = useQueryClient();
  const [renaming, setRenaming] = useState<Collection | null>(null);
  const [removing, setRemoving] = useState<Collection | null>(null);
  const remove = useMutation({
    mutationFn: (name: string) => api.post("/collections/remove", { name }),
    onSuccess: () => {
      setRemoving(null);
      return queryClient.invalidateQueries({ queryKey: ["games"] });
    },
  });

  return (
    <Stack gap={24}>
      <PageHeader title={t("collections")} />
      <QueryView query={collections}>
        {(all) =>
          all.length === 0 ? (
            <Stack align="flex-start" maw="64ch">
              <Text c="dimmed">{t("noCollections")}</Text>
              <Button component={Link} to="/library" variant="default">
                {t("library")}
              </Button>
            </Stack>
          ) : (
            <ListTable minWidth={560}>
              <Table.Thead>
                <Table.Tr>
                  <Table.Th>{t("name")}</Table.Th>
                  <Table.Th>{t("games")}</Table.Th>
                  <Table.Th />
                  <Table.Th />
                </Table.Tr>
              </Table.Thead>
              <Table.Tbody>
                {all.map((collection) => (
                  <Table.Tr key={collection.name}>
                    <Table.Td>
                      <Anchor
                        component={Link}
                        to={collectionLink(collection.name)}
                        size="sm"
                        style={{ overflowWrap: "anywhere" }}
                      >
                        {collection.name}
                      </Anchor>
                    </Table.Td>
                    <Table.Td className="tabular" data-label={t("games")}>
                      {formatNumber(collection.count)}
                    </Table.Td>
                    <Table.Td>
                      <span className="cover-strip">
                        {collection.covers.map((cover) => (
                          <img key={cover} src={`/api/v1/covers/${cover}`} alt="" loading="lazy" />
                        ))}
                      </span>
                    </Table.Td>
                    <Table.Td className="list-actions">
                      <Menu position="bottom-end" shadow="sm">
                        <Menu.Target>
                          <ActionIcon
                            variant="subtle"
                            color="gray"
                            aria-label={`${t("moreActions")}: ${collection.name}`}
                          >
                            <Ellipsis size={16} strokeWidth={1.5} aria-hidden />
                          </ActionIcon>
                        </Menu.Target>
                        <Menu.Dropdown>
                          <Menu.Item onClick={() => setRenaming(collection)}>
                            {t("rename")}
                          </Menu.Item>
                          <Menu.Item
                            onClick={() => {
                              remove.reset();
                              setRemoving(collection);
                            }}
                          >
                            {t("remove")}
                          </Menu.Item>
                        </Menu.Dropdown>
                      </Menu>
                    </Table.Td>
                  </Table.Tr>
                ))}
              </Table.Tbody>
            </ListTable>
          )
        }
      </QueryView>
      {renaming && (
        <RenameModal
          collection={renaming}
          others={(collections.data ?? []).filter((c) => c.name !== renaming.name)}
          onClose={() => setRenaming(null)}
        />
      )}
      {removing && (
        <ConfirmModal
          title={removing.name}
          text={t("confirmRemoveCollection")}
          error={remove.error}
          loading={remove.isPending}
          onConfirm={() => remove.mutate(removing.name)}
          onClose={() => setRemoving(null)}
        />
      )}
    </Stack>
  );
}

function RenameModal(props: {
  collection: Collection;
  others: Collection[];
  onClose: () => void;
}) {
  const { t } = useI18n();
  const queryClient = useQueryClient();
  const [name, setName] = useState(props.collection.name);
  const same = (other: Collection) => other.name.toLowerCase() === name.trim().toLowerCase();
  const joined = props.others.find(same);
  const save = useMutation({
    mutationFn: () =>
      api.post("/collections/rename", { name: props.collection.name, new_name: name }),
    onSuccess: () => {
      props.onClose();
      return queryClient.invalidateQueries({ queryKey: ["games"] });
    },
  });
  return (
    <Modal opened onClose={props.onClose} title={t("rename")}>
      <form
        onSubmit={(event) => {
          event.preventDefault();
          save.mutate();
        }}
      >
        <Stack>
          <TextInput
            label={t("name")}
            data-autofocus
            maxLength={100}
            value={name}
            onChange={(event) => setName(event.currentTarget.value)}
          />
          {joined && <Text size="sm">{t("joinCollections", { name: joined.name })}</Text>}
          <ErrorAlert error={save.error} />
          <Buttons
            label={t(joined ? "merge" : "save")}
            loading={save.isPending}
            disabled={!name.trim()}
            onClose={props.onClose}
          />
        </Stack>
      </form>
    </Modal>
  );
}

function Buttons(props: {
  label: string;
  loading: boolean;
  disabled?: boolean;
  onClose: () => void;
}) {
  const { t } = useI18n();
  return (
    <Group justify="flex-end">
      <Button variant="default" onClick={props.onClose}>
        {t("cancel")}
      </Button>
      <Button type="submit" loading={props.loading} disabled={props.disabled}>
        {props.label}
      </Button>
    </Group>
  );
}

/** Asks for the collection that the chosen games go into. */
export function AddToCollectionModal(props: {
  count: string;
  selection: { ids: number[] } | { filter: Record<string, string> };
  onClose: () => void;
  onDone: () => void;
}) {
  const { t } = useI18n();
  const queryClient = useQueryClient();
  const collections = useCollections();
  const [name, setName] = useState("");
  const add = useMutation({
    mutationFn: () => api.post("/collections/add", { name, ...props.selection }),
    onSuccess: () => {
      props.onDone();
      return queryClient.invalidateQueries({ queryKey: ["games"] });
    },
  });
  return (
    <Modal opened onClose={props.onClose} title={t("addToCollection")}>
      <form
        onSubmit={(event) => {
          event.preventDefault();
          add.mutate();
        }}
      >
        <Stack>
          <Text size="sm">{t("gameCount", { count: props.count })}</Text>
          <Autocomplete
            label={t("collection")}
            description={t("collectionHint")}
            data-autofocus
            maxLength={100}
            data={collections.data?.map((c) => c.name) ?? []}
            value={name}
            onChange={setName}
          />
          <ErrorAlert error={add.error} />
          <Buttons
            label={t("add")}
            loading={add.isPending}
            disabled={!name.trim()}
            onClose={props.onClose}
          />
        </Stack>
      </form>
    </Modal>
  );
}

/** All collections of one game. */
export function GameCollectionsModal(props: {
  game: { id: number; collections: string[] };
  onClose: () => void;
  onSaved: () => Promise<void>;
}) {
  const { t } = useI18n();
  const collections = useCollections();
  const [names, setNames] = useState(props.game.collections);
  const save = useMutation({
    mutationFn: () => api.put(`/collections/of-game/${props.game.id}`, { names }),
    onSuccess: () => {
      props.onClose();
      return props.onSaved();
    },
  });
  return (
    <Modal opened onClose={props.onClose} title={t("collections")}>
      <form
        onSubmit={(event) => {
          event.preventDefault();
          save.mutate();
        }}
      >
        <Stack>
          <TagsInput
            aria-label={t("collections")}
            description={t("collectionsHint")}
            data-autofocus
            splitChars={[]}
            maxTags={100}
            acceptValueOnBlur
            data={collections.data?.map((c) => c.name) ?? []}
            value={names}
            onChange={setNames}
          />
          <ErrorAlert error={save.error} />
          <Buttons label={t("save")} loading={save.isPending} onClose={props.onClose} />
        </Stack>
      </form>
    </Modal>
  );
}
