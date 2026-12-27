import { useEffect, useRef, useState } from "react";
import {
  Alert,
  Button,
  Checkbox,
  Form,
  Input,
  InputNumber,
  Modal,
  Select,
  Tabs,
} from "antd";

type SettingsResponse = {
  values: Record<string, unknown>;
  has_secret: Record<string, boolean>;
  oss_available: boolean;
};

type Props = {
  open: boolean;
  onClose: () => void;
  onSaved: (ossAvailable: boolean) => void;
  onRefreshStatus: () => Promise<void> | void;
  ocrStatus: {
    toc: {
      state: "online" | "offline" | "unconfigured" | "unknown";
      detail: string;
    };
    page: {
      state: "online" | "offline" | "unconfigured" | "unknown";
      detail: string;
    };
  };
  lastProbeAt: string;
  probing: boolean;
};

const secretFields = [
  "vl_rec_api_key",
  "toc_api_key",
  "oss_access_key",
  "oss_secret_key",
] as const;
type SecretField = (typeof secretFields)[number];

async function requestJson<T>(url: string, init?: RequestInit): Promise<T> {
  const controller = new AbortController();
  const timeout = window.setTimeout(() => controller.abort(), 12_000);
  try {
    const response = await fetch(url, { ...init, signal: controller.signal });
    const payload = await response.json().catch(() => ({}));
    if (!response.ok) {
      const detail = payload.detail || payload.error;
      throw new Error(detail || `请求失败（${response.status}）`);
    }
    return payload as T;
  } catch (error) {
    if (error instanceof DOMException && error.name === "AbortError") {
      throw new Error("请求超时，请检查服务连接后重试。");
    }
    throw error;
  } finally {
    window.clearTimeout(timeout);
  }
}

function Field({
  label,
  name,
  children,
  help,
}: {
  label: string;
  name: string;
  children: React.ReactNode;
  help?: string;
}) {
  return (
    <Form.Item label={label} name={name} extra={help}>
      {children}
    </Form.Item>
  );
}

export default function ServiceSettingsModal({
  open,
  onClose,
  onSaved,
  onRefreshStatus,
  ocrStatus,
  lastProbeAt,
  probing,
}: Props) {
  const [form] = Form.useForm<Record<string, unknown>>();
  const [hasSecret, setHasSecret] = useState<Record<string, boolean>>({});
  const [clearSecret, setClearSecret] = useState<Record<string, boolean>>({});
  const [loading, setLoading] = useState(false);
  const [saving, setSaving] = useState(false);
  const [error, setError] = useState("");
  const [saved, setSaved] = useState(false);
  const loadIdRef = useRef(0);
  const baselineRef = useRef<Record<string, unknown>>({});

  const loadSettings = async () => {
    const loadId = ++loadIdRef.current;
    setLoading(true);
    setError("");
    setSaved(false);
    for (const field of secretFields) form.setFieldValue(field, "");
    setClearSecret({});
    try {
      const payload = await requestJson<SettingsResponse>("/api/settings");
      if (loadId !== loadIdRef.current) return;
      form.resetFields();
      form.setFieldsValue(payload.values || {});
      for (const field of secretFields) form.setFieldValue(field, "");
      baselineRef.current = payload.values || {};
      setHasSecret(payload.has_secret || {});
      setClearSecret({});
      onSaved(Boolean(payload.oss_available));
    } catch (reason) {
      if (loadId === loadIdRef.current) {
        setError(reason instanceof Error ? reason.message : "无法读取配置。");
      }
    } finally {
      if (loadId === loadIdRef.current) setLoading(false);
    }
  };

  useEffect(() => {
    if (!open) return;
    void loadSettings();
    return () => {
      loadIdRef.current += 1;
    };
  }, [open]);

  const saveSettings = async () => {
    try {
      const values = await form.validateFields();
      const patch: Record<string, unknown> = {};
      for (const [field, value] of Object.entries(values)) {
        if (secretFields.includes(field as SecretField)) continue;
        if (!Object.is(value, baselineRef.current[field])) patch[field] = value;
      }
      for (const field of secretFields) {
        const value = values[field];
        if (clearSecret[field]) patch[field] = "";
        else if (typeof value === "string" && value.length > 0)
          patch[field] = value;
        else delete patch[field];
      }
      const endpointSecrets: Array<[string, SecretField[]]> = [
        ["toc_api_base_url", ["toc_api_key"]],
        ["vl_rec_server_url", ["vl_rec_api_key"]],
        ["oss_endpoint", ["oss_access_key", "oss_secret_key"]],
      ];
      for (const [endpoint, secrets] of endpointSecrets) {
        if (!Object.prototype.hasOwnProperty.call(patch, endpoint)) continue;
        for (const secret of secrets) {
          if (
            hasSecret[secret] &&
            !Object.prototype.hasOwnProperty.call(patch, secret)
          ) {
            throw new Error(
              `修改了端点，请重新填写 ${secret}，或明确清除该密钥。`,
            );
          }
        }
      }
      if (!Object.keys(patch).length) {
        setSaved(true);
        return;
      }
      setSaving(true);
      setError("");
      setSaved(false);
      const payload = await requestJson<SettingsResponse>("/api/settings", {
        method: "PUT",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify(patch),
      });
      form.setFieldsValue(payload.values || {});
      for (const field of secretFields) form.setFieldValue(field, "");
      baselineRef.current = payload.values || {};
      setHasSecret(payload.has_secret || {});
      setClearSecret({});
      onSaved(Boolean(payload.oss_available));
      setSaved(true);
      onRefreshStatus();
    } catch (reason) {
      if (reason instanceof Error) setError(reason.message);
    } finally {
      setSaving(false);
    }
  };

  const closeModal = () => {
    for (const field of secretFields) form.setFieldValue(field, "");
    setClearSecret({});
    setError("");
    onClose();
  };

  const secretInput = (field: SecretField, label: string) => (
    <div className="settings-secret-field">
      <Field
        label={label}
        name={field}
        help={
          hasSecret[field]
            ? "已配置。留空会保留现有密钥；修改服务地址时需重填。"
            : "尚未配置。"
        }
      >
        <Input.Password
          autoComplete="new-password"
          placeholder={hasSecret[field] ? "已配置，留空保持不变" : "输入密钥"}
          disabled={Boolean(clearSecret[field]) || loading || saving}
          onChange={() =>
            setClearSecret((current) => ({ ...current, [field]: false }))
          }
        />
      </Field>
      {hasSecret[field] && (
        <Checkbox
          className="settings-clear-secret"
          checked={Boolean(clearSecret[field])}
          disabled={loading || saving}
          onChange={(event) => {
            setClearSecret((current) => ({
              ...current,
              [field]: event.target.checked,
            }));
            if (event.target.checked) form.setFieldValue(field, "");
          }}
        >
          清除密钥
        </Checkbox>
      )}
    </div>
  );

  const deviceOptions = [
    { label: "继承正文 OCR", value: "" },
    { label: "CPU", value: "cpu" },
    { label: "GPU", value: "gpu" },
  ];

  return (
    <Modal
      title="OCR 与 OSS 设置"
      open={open}
      onCancel={closeModal}
      width="min(720px, calc(100vw - 20px))"
      destroyOnHidden={false}
      className="service-settings-modal"
      footer={
        <div className="settings-footer">
          <span className={saved ? "settings-saved" : "settings-footer-hint"}>
            {saved
              ? "配置已保存，OSS 开关已更新"
              : "密码仅在本次提交时发送，不会显示或保存在浏览器"}
          </span>
          <div>
            <Button onClick={closeModal}>关闭</Button>
            <Button
              type="primary"
              loading={saving}
              disabled={loading}
              onClick={() => void saveSettings()}
            >
              保存配置
            </Button>
          </div>
        </div>
      }
    >
      {error && (
        <Alert
          className="settings-error"
          type="error"
          showIcon
          message={error}
          closable
          onClose={() => setError("")}
        />
      )}
      <div className="settings-modal-tools">
        <div className="settings-status-summary">
          {(["toc", "page"] as const).map((kind) => {
            const service = ocrStatus[kind];
            return (
              <span className="settings-status" key={kind}>
                <i className={`ocr-status-dot ${service.state}`} />
                <b>{kind === "toc" ? "目录 OCR" : "正文 OCR"}</b>
                <em>{service.detail}</em>
              </span>
            );
          })}
          <small>
            状态针对已保存配置 · 上次探测：{lastProbeAt || "等待探测"}
          </small>
        </div>
        <div className="settings-modal-actions">
          <Button
            size="small"
            loading={probing}
            onClick={() => void onRefreshStatus()}
          >
            立即探测
          </Button>
          <Button
            size="small"
            loading={loading}
            onClick={() => void loadSettings()}
          >
            重新读取
          </Button>
        </div>
      </div>
      <Form form={form} layout="vertical" className="service-settings-form">
        <Tabs
          defaultActiveKey="toc"
          items={[
            {
              key: "toc",
              label: "目录 OCR",
              forceRender: true,
              children: (
                <div className="settings-fields-grid">
                  <Field label="模型目录（与正文 OCR 共用）" name="model_dir">
                    <Input placeholder="留空使用服务默认配置" />
                  </Field>
                  <Field label="目录识别 API 地址" name="toc_api_base_url">
                    <Input placeholder="http://127.0.0.1:8000/v1" />
                  </Field>
                  <Field label="目录识别模型名" name="toc_vllm_name">
                    <Input placeholder="目录识别模型名称" />
                  </Field>
                  {secretInput("toc_api_key", "目录识别 API Key")}
                  <Field label="目录 OCR 引擎" name="toc_ocr_engine">
                    <Input placeholder="留空使用默认引擎" />
                  </Field>
                  <Field label="目录 OCR 设备" name="toc_ocr_device">
                    <Select options={deviceOptions} />
                  </Field>
                </div>
              ),
            },
            {
              key: "page",
              label: "页面 OCR",
              forceRender: true,
              children: (
                <div className="settings-fields-grid">
                  <Field label="正文 OCR 引擎" name="ocr_engine">
                    <Input placeholder="留空使用默认引擎" />
                  </Field>
                  <Field label="正文 OCR 设备" name="ocr_device">
                    <Select
                      options={[
                        { label: "默认", value: "" },
                        { label: "CPU", value: "cpu" },
                        { label: "GPU", value: "gpu" },
                      ]}
                    />
                  </Field>
                  <Field label="vLLM Server 地址" name="vl_rec_server_url">
                    <Input placeholder="http://127.0.0.1:8080/v1" />
                  </Field>
                  <Field label="正文 OCR 模型名" name="vl_rec_api_model_name">
                    <Input placeholder="PaddleOCR-VL-1.6-0.9B" />
                  </Field>
                  {secretInput("vl_rec_api_key", "正文 OCR API Key")}
                  <Field label="最大并发数" name="vl_rec_max_concurrency">
                    <InputNumber min={1} max={128} style={{ width: "100%" }} />
                  </Field>
                </div>
              ),
            },
            {
              key: "oss",
              label: "OSS",
              forceRender: true,
              children: (
                <div className="settings-fields-grid">
                  <Field label="Endpoint" name="oss_endpoint">
                    <Input placeholder="oss-cn-hangzhou.aliyuncs.com" />
                  </Field>
                  {secretInput("oss_access_key", "Access Key")}
                  {secretInput("oss_secret_key", "Secret Key")}
                  <Field label="Bucket" name="oss_bucket">
                    <Input />
                  </Field>
                  <Field label="Region" name="oss_region">
                    <Input placeholder="可选" />
                  </Field>
                  <Field label="对象前缀" name="oss_prefix">
                    <Input placeholder="可选" />
                  </Field>
                  <Field label="公开图片基础地址" name="oss_public_base_url">
                    <Input placeholder="可选，例如 CDN 地址" />
                  </Field>
                  <Form.Item
                    name="oss_use_ssl"
                    valuePropName="checked"
                    label="HTTPS"
                  >
                    <Checkbox>OSS Endpoint 使用 SSL</Checkbox>
                  </Form.Item>
                </div>
              ),
            },
          ]}
        />
      </Form>
    </Modal>
  );
}
