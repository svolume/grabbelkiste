import {
  Anchor, Button, Pagination, Select, Stack, Table, Text,
} from "@mantine/core";
import { useDebouncedValue } from "@mantine/hooks";
import { keepPreviousData, useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import { useState } from "react";
import { Link } from "react-router";
import { api, type Wish } from "../api";
import { ErrorAlert, ListTable, PageHeader, QueryView, SearchInput } from "../components";
import { useI18n } from "../i18n";
import { AddGameModal } from "./library";
import { usePlatforms } from "./PlatformsPage";

const PAGE_SIZE = 50;

export function WishlistPage() {
  const { t, formatDate, formatNumber } = useI18n();
  const platforms = usePlatforms();
  const queryClient = useQueryClient();
  const [search, setSearch] = useState("");
  const [debouncedSearch] = useDebouncedValue(search.trim(), 250);
  const [platform, setPlatform] = useState<string | null>(null);
  const [page, setPage] = useState(1);
  const [adding, setAdding] = useState(false);

  const params = new URLSearchParams({
    limit: String(PAGE_SIZE),
    offset: String((page - 1) * PAGE_SIZE),
    search: debouncedSearch,
    ...(platform && { platform }),
  }).toString();
  const wishes = useQuery({
    queryKey: ["games", "wishes", params],
    queryFn: () => api.get<{ total: number; items: Wish[] }>(`/wishes?${params}`),
    placeholderData: keepPreviousData,
  });
  const pages = Math.max(1, Math.ceil((wishes.data?.total ?? 0) / PAGE_SIZE));
  if (wishes.data && !wishes.isPlaceholderData && page > pages) setPage(pages);

  const remove = useMutation({
    mutationFn: (id: number) => api.delete(`/wishes/${id}`),
    onSuccess: () => queryClient.invalidateQueries({ queryKey: ["games"] }),
  });

  return (
    <Stack gap={24}>
      <PageHeader
        title={t("wishlist")}
        count={wishes.data && t("foundCount", { count: formatNumber(wishes.data.total) })}
      >
        <Button onClick={() => setAdding(true)}>{t("addGame")}</Button>
      </PageHeader>
      <div className="toolbar">
        <SearchInput
          value={search}
          onChange={(value) => {
            setSearch(value);
            setPage(1);
          }}
        />
        <Select
          className="toolbar-select"
          aria-label={t("platform")}
          placeholder={t("allPlatforms")}
          clearable
          searchable
          data={platforms.data?.map((p) => ({ value: String(p.id), label: p.name })) ?? []}
          value={platform}
          onChange={(value) => {
            setPlatform(value);
            setPage(1);
          }}
        />
      </div>
      <ErrorAlert error={remove.error} />
      <QueryView query={wishes}>
        {({ items, total }) =>
          total === 0 ? (
            <Text c="dimmed">
              {t(debouncedSearch || platform ? "foundNoMatch" : "emptyWishlist")}
            </Text>
          ) : (
            <>
              <ListTable minWidth={560}>
                <Table.Thead>
                  <Table.Tr>
                    <Table.Th>{t("game")}</Table.Th>
                    <Table.Th>{t("platform")}</Table.Th>
                    <Table.Th>{t("added")}</Table.Th>
                    <Table.Th />
                  </Table.Tr>
                </Table.Thead>
                <Table.Tbody>
                  {items.map((wish) => (
                    <Table.Tr key={wish.release_id}>
                      <Table.Td>
                        <Anchor component={Link} to={`/library/${wish.game_id}`} size="sm">
                          {wish.title}
                        </Anchor>
                        {wish.year && (
                          <Text span size="sm" c="dimmed" ml={8} className="tabular">
                            {wish.year}
                          </Text>
                        )}
                      </Table.Td>
                      <Table.Td>
                        {platforms.data?.find((p) => p.id === wish.platform_id)?.name}
                      </Table.Td>
                      <Table.Td className="tabular" data-label={t("added")}>
                        {formatDate(wish.created_at)}
                      </Table.Td>
                      <Table.Td className="list-actions">
                        <Button
                          size="compact-sm"
                          variant="subtle"
                          color="gray"
                          loading={remove.isPending && remove.variables === wish.release_id}
                          onClick={() => remove.mutate(wish.release_id)}
                        >
                          {t("remove")}
                        </Button>
                      </Table.Td>
                    </Table.Tr>
                  ))}
                </Table.Tbody>
              </ListTable>
              {pages > 1 && <Pagination total={pages} value={page} onChange={setPage} />}
            </>
          )
        }
      </QueryView>
      {adding && <AddGameModal onClose={() => setAdding(false)} />}
    </Stack>
  );
}
