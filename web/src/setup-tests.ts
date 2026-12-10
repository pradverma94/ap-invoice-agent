// Unmount what each test rendered, so one test's page and its polling do not leak into the next.
import { cleanup } from "@testing-library/react";
import { afterEach } from "vitest";

afterEach(cleanup);
