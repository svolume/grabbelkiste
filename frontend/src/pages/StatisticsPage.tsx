import { Button, Stack, Table, Text } from "@mantine/core";
import { useQuery } from "@tanstack/react-query";
import { Link } from "react-router";
import { api, type Statistics } from "../api";
import { ListTable, PageHeader, QueryView } from "../components";
import { useI18n } from "../i18n";
import { STATUSES, StatusLabel } from "./library";
import { usePlatforms } from "./PlatformsPage";

export function StatisticsPage() {
  const { t, language, formatNumber } = useI18n();
  const statistics = useQuery({
    queryKey: ["games", "statistics"],
    queryFn: () => api.get<Statistics>("/statistics"),
    // Scans and file operations change it too, so look again on every visit.
    staleTime: 0,
  });
  const separator = language === "de" ? "semicolon" : "comma";
  return (
    <Stack gap={24}>
      <PageHeader
        title={t("statistics")}
        count={
          statistics.data && t("gameCount", { count: formatNumber(statistics.data.games) })
        }
      >
        <Button
          component="a"
          variant="default"
          href={`/api/v1/export?format=csv&separator=${separator}`}
          download
        >
          {t("exportAs", { format: "CSV" })}
        </Button>
        <Button component="a" variant="default" href="/api/v1/export?format=json" download>
          {t("exportAs", { format: "JSON" })}
        </Button>
      </PageHeader>
      <QueryView query={statistics}>{(data) => <Numbers data={data} />}</QueryView>
    </Stack>
  );
}

function Numbers({ data }: { data: Statistics }) {
  const { t, formatNumber, formatBytes } = useI18n();
  const platforms = usePlatforms();
  const largest = Math.max(1, ...data.platforms.map((p) => p.size));
  const sizes = [
    { label: t("sizeLibrary"), size: data.size, to: undefined },
    { label: t("sizeOutdated"), size: data.outdated_size, to: "/library?outdated=true" },
    { label: t("sizeImport"), size: data.import_size, to: "/import" },
    { label: t("sizeTrash"), size: data.trash_size, to: "/trash" },
  ];
  return (
    <>
      <div className="figures">
        <dl>
          {sizes.map(({ label, size, to }) => (
            <div key={label}>
              <dt>{to && size > 0 ? <Link to={to}>{label}</Link> : label}</dt>
              <dd>{formatBytes(size)}</dd>
            </div>
          ))}
        </dl>
        <dl>
          {STATUSES.map((status) => (
            <div key={status}>
              <dt>
                <StatusLabel status={status} />
              </dt>
              <dd>{formatNumber(data.statuses[status])}</dd>
            </div>
          ))}
        </dl>
      </div>
      {data.platforms.length === 0 ? (
        <Text c="dimmed">{t("noStatistics")}</Text>
      ) : (
        <ListTable minWidth={640}>
          <Table.Thead>
            <Table.Tr>
              <Table.Th>{t("platform")}</Table.Th>
              <Table.Th w="40%">{t("size")}</Table.Th>
              <Table.Th ta="right">{t("games")}</Table.Th>
              <Table.Th ta="right">{t("files")}</Table.Th>
            </Table.Tr>
          </Table.Thead>
          <Table.Tbody>
            {data.platforms.map((row) => (
              <Table.Tr key={row.platform_id}>
                <Table.Td>
                  <Link className="plain-link" to={`/library?platform=${row.platform_id}`}>
                    {platforms.data?.find((p) => p.id === row.platform_id)?.name}
                  </Link>
                </Table.Td>
                <Table.Td>
                  <span className="size-bar">
                    <span>
                      <span style={{ width: `${(row.size / largest) * 100}%` }} />
                    </span>
                    <span className="tabular">{formatBytes(row.size)}</span>
                  </span>
                </Table.Td>
                <Table.Td className="tabular number" data-label={t("games")}>
                  {formatNumber(row.games)}
                </Table.Td>
                <Table.Td className="tabular number" data-label={t("files")}>
                  {formatNumber(row.files)}
                </Table.Td>
              </Table.Tr>
            ))}
          </Table.Tbody>
        </ListTable>
      )}
    </>
  );
}
