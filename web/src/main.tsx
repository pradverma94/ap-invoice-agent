import { QueryClient, QueryClientProvider } from "@tanstack/react-query";
import React from "react";
import ReactDOM from "react-dom/client";
import { BrowserRouter, Route, Routes } from "react-router-dom";

import { Shell } from "./Shell";
import { Dashboard } from "./pages/Dashboard";
import { InvoicePage } from "./pages/InvoicePage";
import { MasterDataPage } from "./pages/MasterDataPage";
import { RegisterPage } from "./pages/RegisterPage";
import "./styles.css";

ReactDOM.createRoot(document.getElementById("root")!).render(
  <React.StrictMode>
    <QueryClientProvider client={new QueryClient()}>
      <BrowserRouter future={{ v7_startTransition: true, v7_relativeSplatPath: true }}>
        <Routes>
          <Route element={<Shell />}>
            <Route path="/" element={<Dashboard />} />
            <Route path="/invoices/:id" element={<InvoicePage />} />
            <Route path="/register" element={<RegisterPage />} />
            <Route path="/masters" element={<MasterDataPage />} />
            <Route path="*" element={<><h1>Page not found</h1><p className="notice">There is no page here.</p></>} />
          </Route>
        </Routes>
      </BrowserRouter>
    </QueryClientProvider>
  </React.StrictMode>,
);
