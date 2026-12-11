#include <stdio.h>
#include <string.h>
#include <stdlib.h>

#include "nvs_flash.h"
#include "esp_log.h"
#include "esp_wifi.h"
#include "esp_event.h"
#include "esp_netif.h"
#include "esp_system.h"
#include "esp_err.h"
#include "freertos/FreeRTOS.h"
#include "freertos/task.h"

#define WIFI_SSID       "YOUR_WIFI_SSID"
#define WIFI_PASSWORD   "YOUR_WIFI_PASSWORD"
#define NODE_ID         1

static const char *TAG = "CSI_NODE";

/*
 * Keep the callback short. It runs in the Wi-Fi task.
 * We copy only the CSI bytes and a few metadata fields into a queue.
 */
#define CSI_MAX_BYTES 512
#define CSI_QUEUE_LEN 32

typedef struct {
    uint32_t timestamp;
    int8_t rssi;
    int8_t noise_floor;
    uint8_t channel;
    uint16_t len;
    uint8_t first_word_invalid;
    int8_t buf[CSI_MAX_BYTES];
} csi_packet_t;

static QueueHandle_t csi_queue;
static volatile uint32_t csi_dropped_packets = 0;

static void wifi_csi_rx_cb(void *ctx, wifi_csi_info_t *info)
{
    if (info == NULL || info->buf == NULL || info->len <= 0) {
        return;
    }

    csi_packet_t p = {0};

    p.timestamp = info->rx_ctrl.timestamp;
    p.rssi = info->rx_ctrl.rssi;
    p.noise_floor = info->rx_ctrl.noise_floor;
    p.channel = info->rx_ctrl.channel;
    p.first_word_invalid = info->first_word_invalid;

    p.len = info->len;
    if (p.len > CSI_MAX_BYTES) {
        p.len = CSI_MAX_BYTES;
    }
    p.len &= ~((uint16_t)1);

    memcpy(p.buf, info->buf, p.len);

    /*
     * Do not block the Wi-Fi callback if the queue is full.
     * Dropping a sample is safer than delaying the Wi-Fi task.
     */
    if (xQueueSend(csi_queue, &p, 0) != pdTRUE) {
        csi_dropped_packets++;
    }
}

static void csi_print_task(void *arg)
{
    csi_packet_t p;
    uint32_t last_reported_drops = 0;

    printf("CSI_DATA_HEADER,node_id,timestamp,rssi,noise_floor,channel,len,first_word_invalid,data\n");

    while (1) {
        if (xQueueReceive(csi_queue, &p, portMAX_DELAY) == pdTRUE) {
            uint32_t drops = csi_dropped_packets;
            if (drops != last_reported_drops) {
                ESP_LOGW(TAG, "CSI queue full; dropped %lu packet(s) total",
                         (unsigned long)drops);
                last_reported_drops = drops;
            }

            printf("CSI_DATA,%d,%lu,%d,%d,%d,%u,%u,\"[",
                   NODE_ID,
                   (unsigned long)p.timestamp,
                   p.rssi,
                   p.noise_floor,
                   p.channel,
                   (unsigned)p.len,
                   (unsigned)p.first_word_invalid);

            for (uint16_t i = 0; i < p.len; i++) {
                if (i) {
                    putchar(',');
                }
                printf("%d", (int)p.buf[i]);
            }

            printf("]\"\n");
            fflush(stdout);
        }
    }
}

static void wifi_event_handler(void *arg,
                               esp_event_base_t event_base,
                               int32_t event_id,
                               void *event_data)
{
    if (event_base == WIFI_EVENT && event_id == WIFI_EVENT_STA_START) {
        esp_wifi_connect();
    } else if (event_base == WIFI_EVENT &&
               event_id == WIFI_EVENT_STA_DISCONNECTED) {
        ESP_LOGW(TAG, "Wi-Fi disconnected; reconnecting");
        esp_wifi_connect();
    } else if (event_base == IP_EVENT &&
               event_id == IP_EVENT_STA_GOT_IP) {
        ESP_LOGI(TAG, "Got IP");
    }
}

static void wifi_init(void)
{
    ESP_ERROR_CHECK(esp_netif_init());
    ESP_ERROR_CHECK(esp_event_loop_create_default());

    esp_netif_create_default_wifi_sta();

    wifi_init_config_t cfg = WIFI_INIT_CONFIG_DEFAULT();
    ESP_ERROR_CHECK(esp_wifi_init(&cfg));

    ESP_ERROR_CHECK(esp_event_handler_register(
        WIFI_EVENT, ESP_EVENT_ANY_ID, &wifi_event_handler, NULL));
    ESP_ERROR_CHECK(esp_event_handler_register(
        IP_EVENT, IP_EVENT_STA_GOT_IP, &wifi_event_handler, NULL));

    wifi_config_t wifi_config = {
        .sta = {
            .ssid = WIFI_SSID,
            .password = WIFI_PASSWORD,
            .threshold.authmode = WIFI_AUTH_WPA2_PSK,
        },
    };

    ESP_ERROR_CHECK(esp_wifi_set_mode(WIFI_MODE_STA));
    ESP_ERROR_CHECK(esp_wifi_set_storage(WIFI_STORAGE_RAM));
    ESP_ERROR_CHECK(esp_wifi_set_config(WIFI_IF_STA, &wifi_config));

    ESP_ERROR_CHECK(esp_wifi_start());

    /*
     * Disable power save after esp_wifi_start() (calling before start returns
     * ESP_ERR_WIFI_NOT_STARTED) so CSI sampling remains steady.
     */
    ESP_ERROR_CHECK(esp_wifi_set_ps(WIFI_PS_NONE));

    ESP_LOGI(TAG, "Wi-Fi started");
}

static void wifi_csi_init(void)
{
    /*
     * The classic ESP32 CSI configuration uses LLTF/HT-LTF fields.
     * This matches the ESP32-WROOM-32 family API.
     */
    wifi_csi_config_t csi_config = {
        .lltf_en = true,
        .htltf_en = true,
        .stbc_htltf2_en = true,
        .ltf_merge_en = true,
        .channel_filter_en = true,
        .manu_scale = false,
        .shift = false,
    };

    ESP_ERROR_CHECK(esp_wifi_set_csi_config(&csi_config));
    ESP_ERROR_CHECK(esp_wifi_set_csi_rx_cb(wifi_csi_rx_cb, NULL));
    ESP_ERROR_CHECK(esp_wifi_set_csi(true));

    ESP_LOGI(TAG, "CSI enabled");
}

void app_main(void)
{
    esp_err_t ret = nvs_flash_init();

    if (ret == ESP_ERR_NVS_NO_FREE_PAGES ||
        ret == ESP_ERR_NVS_NEW_VERSION_FOUND) {
        ESP_ERROR_CHECK(nvs_flash_erase());
        ret = nvs_flash_init();
    }
    ESP_ERROR_CHECK(ret);

    csi_queue = xQueueCreate(CSI_QUEUE_LEN, sizeof(csi_packet_t));
    if (csi_queue == NULL) {
        ESP_LOGE(TAG, "Could not create CSI queue");
        abort();
    }

    xTaskCreate(csi_print_task, "csi_print_task", 8192, NULL, 4, NULL);

    wifi_init();

    /*
     * CSI must be configured after Wi-Fi initialization.
     * The station receives CSI from packets arriving from the AP.
     */
    wifi_csi_init();

    ESP_LOGI(TAG, "Node %d ready", NODE_ID);
}
