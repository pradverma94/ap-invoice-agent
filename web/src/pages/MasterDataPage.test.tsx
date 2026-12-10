import { screen, within } from "@testing-library/react";
import { expect, test } from "vitest";

import { fakeApi, renderAt } from "../testing";
import { MasterDataPage } from "./MasterDataPage";

test("shows the property master with its approvers and the vendor master, each with its file", async () => {
  fakeApi((path) => path === "/api/masters/properties"
    ? [200, { columns: ["property_code", "property_name", "l1_approver"], rows: [
        { property_code: "P001", property_name: "Lindenhof Residences", l1_approver: "manager.p001@example.test" },
        { property_code: "P002", property_name: "Rheinblick Tower", l1_approver: "real.manager@company.com" },
      ], total: 2,
      sent_to: [{ l1_approver: "ap+manager.p001@gmail.com" }, { l1_approver: "real.manager@company.com" }] }]
    : [200, { columns: ["vendor_code", "vendor_name", "iban"], rows: [{ vendor_code: "V001", vendor_name: "Nordlicht GmbH", iban: "DE34200505501234567890" }], total: 1 }]);
  renderAt("/masters", "/masters", <MasterDataPage />);

  const properties = within(await screen.findByRole("region", { name: "Properties" }));
  expect(properties.getAllByRole("columnheader").map((header) => header.textContent)).toEqual(["Property code", "Property name", "L1 approver"]);
  const redirected = properties.getByText("Lindenhof Residences").closest("tr")!.lastElementChild!;
  expect(redirected.textContent).toBe("ap+manager.p001@gmail.comin the file: manager.p001@example.test");
  expect(properties.getByText("Rheinblick Tower").closest("tr")!.lastElementChild!.textContent).toBe("real.manager@company.com");
  expect(within(await screen.findByRole("region", { name: "Vendors" })).getByText("DE34200505501234567890")).toBeTruthy();
  expect(screen.getByRole("link", { name: "Download property_master.csv" }).getAttribute("href")).toBe("/api/masters/properties/download");
  expect(screen.getByRole("link", { name: "Download vendor_master.csv" }).getAttribute("href")).toBe("/api/masters/vendors/download");
});

test("a master file that is missing says so", async () => {
  fakeApi(() => [503, { detail: "Master file not found: masters/vendor_master.csv" }]);
  renderAt("/masters", "/masters", <MasterDataPage />);
  expect((await screen.findAllByRole("alert"))[0].textContent).toContain("Master file not found");
});
