from __future__ import annotations

PRODUCT = "Lumen"
TARGET = "lumen"
MCU = "LMC5240"
BOARDS = ("main", "head")
MATE = (("main", "J5"), ("head", "J1"))


def _two(a: str, b: str) -> dict:
    return {"1": (None, a), "2": (None, b)}


def _named(pins: list[tuple]) -> dict:
    return {str(n): (name, net) for n, name, net in pins}


MAIN: dict[str, tuple] = {
    "U1": ("LMC5240-QF48", None, "MCU", 2, _named([
        (1, "P0.00/XL1", "XL1"), (2, "P0.01/XL2", "XL2"), (3, "P0.02/AIN0", "VBAT_DIV"), (4, "P0.03/AIN1", None),
        (5, "P0.04/AIN2", "CHG_INT_N"), (6, "P0.05/AIN3", "FG_ALRT_N"), (7, "P0.11", "BTN_N"), (8, "P0.13", "STATUS_LED"),
        (9, "P0.17", "NOR_CS_N"), (10, "P0.19", "FLASH_SCK"), (11, "P0.20", "FLASH_MOSI"), (12, "P0.21", "FLASH_MISO"),
        (13, "P0.26", "I2C_SCL"), (14, "P0.27", "I2C_SDA"), (15, "P0.29/AIN5", "NTC_SENSE"), (16, "P0.30/AIN6", "SNS_EN"),
        (17, "P1.02", "ALS_INT_N"), (18, "P1.07", "LED_EN"), (19, "P1.08", "LED_PWM"), (20, "P1.10", "TP_DBG"),
        (21, "P2.04", "IMU_INT1"), (22, "P2.06", "USB_DET"), (23, "VDD", "3V3"), (24, "VDD", "3V3"), (25, "VSS", "GND"),
        (26, "SWDIO", "SWDIO"), (27, "SWDCLK", "SWDCLK"), (28, "NRESET", "NRESET"), (29, "DEC1", "DEC1"),
        (30, "P1.11", None), (31, "P2.00", None)])),
    "U2": ("CHG4057", None, "charger", 1, _named([
        (1, "IN", "VBUS"), (2, "SYS", "VSYS"), (3, "BAT", "VBAT"), (4, "ISET", "CHG_PROG"), (5, "SDA", "I2C_SDA"),
        (6, "SCL", "I2C_SCL"), (7, "INT", "CHG_INT_N"), (8, "GND", "GND")])),
    "U3": ("FGA210", None, "fuel gauge", 1, _named([
        (1, "VDD", "VBAT"), (2, "CELL", "VBAT"), (3, "SDA", "I2C_SDA"), (4, "SCL", "I2C_SCL"), (5, "ALRT", "FG_ALRT_N"),
        (6, "GND", "GND")])),
    "U4": ("BBR3300", None, "3.3 V buck-boost", 1, _named([
        (1, "VIN", "VSYS"), (2, "EN", "VSYS"), (3, "SW1", "BB_SW1"), (4, "SW2", "BB_SW2"), (5, "VOUT", "3V3"),
        (6, "PG", "PG_3V3"), (7, "GND", "GND")])),
    "U5": ("LXB6120", None, "LED boost driver", 3, _named([
        (1, "VIN", "VSYS"), (2, "EN", "LED_EN"), (3, "DIM", "LED_PWM"), (4, "SW", "LED_SW"), (5, "OVP", "VLED"),
        (6, "FB", "LED_FB"), (7, "GND", "GND")])),
    "U6": ("NF25Q32", None, "SPI NOR flash", 4, _named([
        (1, "CS#", "NOR_CS_N"), (2, "SO", "FLASH_MISO"), (3, "WP#", "FLASH_WP_N"), (4, "GND", "GND"),
        (5, "SI", "FLASH_MOSI"), (6, "SCK", "FLASH_SCK"), (7, "HOLD#", "FLASH_HOLD_N"), (8, "VCC", "3V3")])),
    "U7": ("IMX330", None, "accelerometer", 4, _named([
        (1, "VDD", "3V3_SNS"), (2, "VDDIO", "3V3_SNS"), (3, "SCL", "I2C_SCL"), (4, "SDA", "I2C_SDA"),
        (5, "SA0", "IMU_SA0"), (6, "INT1", "IMU_INT1"), (7, "GND", "GND"), (8, "CS", "3V3_SNS")])),
    "U8": ("LSW801", None, "load switch", 4, _named([
        (1, "VIN", "3V3"), (2, "EN", "SNS_EN"), (3, "VOUT", "3V3_SNS"), (4, "GND", "GND")])),
    "BT1": ("LC1200", None, "Li-ion cell", 1, _named([(1, "+", "VBAT"), (2, "-", "GND")])),
    "J1": ("USBC-6P", None, "USB-C power", 1, _named([(1, "VBUS", "VBUS"), (2, "CC1", "CC1"), (3, "CC2", "CC2"), (4, "GND", "GND")])),
    "J3": ("HDR-5", None, "debug header", 2, _named([(1, "VTREF", "3V3"), (2, "SWDIO", "SWDIO"), (3, "SWDCLK", "SWDCLK"),
                                                      (4, "NRESET", "NRESET"), (5, "GND", "GND")])),
    "J5": ("FPC-8", None, "head board connector", 5, _named([
        (1, None, "VLED"), (2, None, "LED_FB"), (3, None, "3V3_SNS"), (4, None, "GND"), (5, None, "I2C_SCL"),
        (6, None, "I2C_SDA"), (7, None, "ALS_INT_N"), (8, None, "NTC_SENSE")])),
    "Y1": ("XT32K", "32.768kHz", "crystal", 2, _two("XL1", "XL2")),
    "L1": (None, "1.5uH", "inductor", 1, _two("BB_SW1", "BB_SW2")),
    "L2": (None, "4.7uH", "inductor", 3, _two("VSYS", "LED_SW")),
    "D1": ("LGR-0603", None, "status LED", 2, _named([(1, "A", "LED_STAT_A"), (2, "K", "STATUS_LED")])),
    "D4": ("SBX140", None, "Schottky", 3, _named([(1, "A", "LED_SW"), (2, "K", "VLED")])),
    "SW1": ("TSW-3X4", None, "button", 2, _two("BTN_N", "GND")),
    "R1": (None, "5.1kΩ", "", 1, _two("CC1", "GND")),
    "R2": (None, "5.1kΩ", "", 1, _two("CC2", "GND")),
    "R3": (None, "2.0kΩ", "", 1, _two("CHG_PROG", "GND")),
    "R4": (None, "100kΩ", "", 1, _two("PG_3V3", "3V3")),
    "R6": (None, "4.7kΩ", "", 2, _two("I2C_SCL", "3V3")),
    "R7": (None, "4.7kΩ", "", 2, _two("I2C_SDA", "3V3")),
    "R8": (None, "10kΩ", "", 1, _two("FG_ALRT_N", "3V3")),
    "R9": (None, "1kΩ", "", 2, _two("3V3", "LED_STAT_A")),
    "R10": (None, "1MΩ", "", 2, _two("VBAT", "VBAT_DIV")),
    "R11": (None, "1MΩ", "", 2, _two("VBAT_DIV", "GND")),
    "R12": (None, "100kΩ", "", 4, _two("SNS_EN", "GND")),
    "R14": (None, "100kΩ", "", 3, _two("LED_EN", "GND")),
    "R15": (None, "0.68Ω", "", 3, _two("LED_FB", "GND")),
    "R16": (None, "10kΩ", "", 4, _two("NOR_CS_N", "3V3")),
    "R17": (None, "10kΩ", "", 4, _two("FLASH_WP_N", "3V3")),
    "R18": (None, "10kΩ", "", 4, _two("FLASH_HOLD_N", "3V3")),
    "R19": (None, "10kΩ", "", 4, _two("IMU_SA0", "3V3_SNS")),
    "R20": (None, "100kΩ", "", 2, _two("VBUS", "USB_DET")),
    "R21": (None, "100kΩ", "", 2, _two("USB_DET", "GND")),
    "C1": (None, "12pF", "", 2, _two("XL1", "GND")),
    "C2": (None, "12pF", "", 2, _two("XL2", "GND")),
    "C3": (None, "10uF", "", 1, _two("VBUS", "GND")),
    "C4": (None, "10uF", "", 1, _two("VBAT", "GND")),
    "C5": (None, "22uF", "", 1, _two("VSYS", "GND")),
    "C6": (None, "22uF", "", 1, _two("3V3", "GND")),
    "C7": (None, "100nF", "", 2, _two("3V3", "GND")),
    "C8": (None, "100nF", "", 2, _two("3V3", "GND")),
    "C9": (None, "1uF", "", 2, _two("DEC1", "GND")),
    "C10": (None, "100nF", "", 4, _two("3V3", "GND")),
    "C11": (None, "100nF", "", 4, _two("3V3_SNS", "GND")),
    "C12": (None, "4.7uF", "", 3, _two("VLED", "GND")),
    "C13": (None, "10uF", "", 3, _two("VSYS", "GND")),
    "C14": (None, "100nF", "", 2, _two("VBAT_DIV", "GND")),
    "TP1": (None, None, "test point", 5, {"1": (None, "VSYS")}),
    "TP2": (None, None, "test point", 5, {"1": (None, "PG_3V3")}),
    "TP3": (None, None, "test point", 5, {"1": (None, "3V3")}),
    "TP4": (None, None, "test point", 5, {"1": (None, "VLED")}),
    "TP5": (None, None, "test point", 5, {"1": (None, "TP_DBG")}),
    "TP6": (None, None, "test point", 5, {"1": (None, "GND")}),
    "TP7": (None, None, "test point", 5, {"1": (None, "VBAT")}),
}

HEAD: dict[str, tuple] = {
    "J1": ("FPC-8", None, "main board connector", 1, _named([
        (1, None, "VLED"), (2, None, "LED_K"), (3, None, "3V3_SNS"), (4, None, "GND"), (5, None, "I2C_SCL"),
        (6, None, "I2C_SDA"), (7, None, "ALS_INT_N"), (8, None, "NTC_SENSE")])),
    "D1": ("LHW-3535", None, "white LED", 1, _named([(1, "A", "VLED"), (2, "K", "LED_M1")])),
    "D2": ("LHW-3535", None, "white LED", 1, _named([(1, "A", "LED_M1"), (2, "K", "LED_M2")])),
    "D3": ("LHW-3535", None, "white LED", 1, _named([(1, "A", "LED_M2"), (2, "K", "LED_K")])),
    "U1": ("ALS17", None, "ambient light sensor", 2, _named([
        (1, "VDD", "3V3_SNS"), (2, "SCL", "I2C_SCL"), (3, "SDA", "I2C_SDA"), (4, "INT", "ALS_INT_N"),
        (5, "ADDR", "GND"), (6, "GND", "GND")])),
    "R1": (None, "10kΩ", "", 2, _two("ALS_INT_N", "3V3_SNS")),
    "R2": (None, "10kΩ", "", 2, _two("3V3_SNS", "NTC_SENSE")),
    "RT1": ("NTC10K-3435", "10kΩ", "NTC thermistor", 2, _two("NTC_SENSE", "GND")),
    "C1": (None, "100nF", "", 2, _two("3V3_SNS", "GND")),
    "C2": (None, "100nF", "", 2, _two("NTC_SENSE", "GND")),
    "C3": (None, "1uF", "", 1, _two("VLED", "GND")),
    "TP1": (None, None, "test point", 2, {"1": (None, "3V3_SNS")}),
}

SHEETS = {
    "main": {1: "Power: USB-C input, charger, cell, fuel gauge, 3.3 V buck-boost", 2: "MCU, crystal, debug header, status LED, button",
             3: "LED boost driver", 4: "Flash, accelerometer, sensor supply switch", 5: "Head board connector and test points"},
    "head": {1: "LED string and main board connector", 2: "Ambient light sensor and NTC"},
}

BOARD_DTS = """/dts-v1/;
#include <lumen/lmc5240.dtsi>
#include <zephyr/dt-bindings/gpio/gpio.h>
#include <zephyr/dt-bindings/pwm/pwm.h>
#include <zephyr/dt-bindings/i2c/i2c.h>

/ {
	model = "Lumen bike light";
	compatible = "lumen,lumen";

	chosen {
		zephyr,flash-controller = &flash0;
	};

	buttons {
		compatible = "gpio-keys";
		btn0: btn_0 {
			gpios = <&gpio0 11 (GPIO_ACTIVE_LOW | GPIO_PULL_UP)>;
		};
	};

	leds {
		compatible = "gpio-leds";
		status_led: led_0 {
			gpios = <&gpio0 13 GPIO_ACTIVE_LOW>;
		};
	};

	sns_switch: regulator-sns {
		compatible = "regulator-fixed";
		regulator-name = "3v3_sns";
		enable-gpios = <&gpio0 30 GPIO_ACTIVE_HIGH>;
	};

	led_boost: led-boost {
		compatible = "lumen,led-boost";
		enable-gpios = <&gpio1 7 GPIO_ACTIVE_HIGH>;
		pwms = <&pwm0 0 PWM_USEC(50) PWM_POLARITY_NORMAL>;
	};

	vbat: vbat {
		compatible = "voltage-divider";
		io-channels = <&adc 0>;
		output-ohms = <1000000>;
		full-ohms = <2000000>;
	};

	zephyr,user {
		usb-det-gpios = <&gpio2 6 GPIO_ACTIVE_HIGH>;
	};
};

&pinctrl {
	i2c1_default: i2c1_default {
		group1 {
			psels = <NRF_PSEL(TWIM_SCL, 0, 26)>, <NRF_PSEL(TWIM_SDA, 0, 27)>;
		};
	};
	spi0_default: spi0_default {
		group1 {
			psels = <NRF_PSEL(SPIM_SCK, 0, 19)>, <NRF_PSEL(SPIM_MOSI, 0, 20)>, <NRF_PSEL(SPIM_MISO, 0, 21)>;
		};
	};
	pwm0_default: pwm0_default {
		group1 {
			psels = <NRF_PSEL(PWM_OUT0, 1, 8)>;
		};
	};
};

&gpio0 {
	status = "okay";
};

&gpio1 {
	status = "okay";
};

&gpio2 {
	status = "okay";
};

&pwm0 {
	status = "okay";
	pinctrl-0 = <&pwm0_default>;
	pinctrl-names = "default";
};

&adc {
	status = "okay";
	#address-cells = <1>;
	#size-cells = <0>;
	channel@0 {
		reg = <0>;
		zephyr,input-positive = <NRF_SAADC_AIN0>;
	};
	channel@5 {
		reg = <5>;
		zephyr,input-positive = <NRF_SAADC_AIN5>;
	};
};

&i2c1 {
	status = "okay";
	clock-frequency = <I2C_BITRATE_FAST>;
	pinctrl-0 = <&i2c1_default>;
	pinctrl-names = "default";

	charger: charger@6b {
		compatible = "lumen,chg4057";
		reg = <0x6b>;
		int-gpios = <&gpio0 4 GPIO_ACTIVE_LOW>;
		constant-charge-current-microamp = <500000>;
		constant-charge-voltage-max-microvolt = <4200000>;
	};

	fuel_gauge: fuel-gauge@36 {
		compatible = "lumen,fga210";
		reg = <0x36>;
		alert-gpios = <&gpio0 5 GPIO_ACTIVE_LOW>;
		design-capacity-mah = <1200>;
	};

	imu: imu@19 {
		compatible = "lumen,imx330";
		reg = <0x19>;
		int1-gpios = <&gpio2 4 GPIO_ACTIVE_HIGH>;
		vin-supply = <&sns_switch>;
	};
};

&spi0 {
	status = "okay";
	pinctrl-0 = <&spi0_default>;
	pinctrl-names = "default";
	cs-gpios = <&gpio0 17 GPIO_ACTIVE_LOW>;

	flash0: flash@0 {
		compatible = "jedec,spi-nor";
		reg = <0>;
		spi-max-frequency = <32000000>;
		size = <DT_SIZE_M(32)>;
		jedec-id = [a5 40 16];
		t-enter-dpd = <3000>;
		t-exit-dpd = <30000>;

		partitions {
			compatible = "fixed-partitions";
			#address-cells = <1>;
			#size-cells = <1>;

			storage_partition: partition@0 {
				label = "storage";
				reg = <0x00000000 0x00010000>;
			};
			logs_partition: partition@10000 {
				label = "logs";
				reg = <0x00010000 0x00070000>;
			};
		};
	};
};
"""

APP_OVERLAY = """/ {
	ntc: ntc {
		compatible = "lumen,ntc-divider";
		io-channels = <&adc 5>;
		pullup-ohms = <10000>;
		nominal-ohms = <10000>;
		beta = <3435>;
	};
};

&i2c1 {
	als: als@29 {
		compatible = "lumen,als17";
		reg = <0x29>;
		int-gpios = <&gpio1 2 GPIO_ACTIVE_LOW>;
		integration-time-ms = <100>;
		vin-supply = <&sns_switch>;
	};
};

&charger {
	constant-charge-voltage-max-microvolt = <4350000>;
};

&imu {
	odr-hz = <100>;
};

&led_boost {
	max-current-microamp = <300000>;
};

&sns_switch {
	startup-delay-us = <2000>;
};
"""

DIRTY_OVERLAY = APP_OVERLAY.replace("startup-delay-us = <2000>;", "startup-delay-us = <6000>;")

PRJ_CONF = """CONFIG_GPIO=y
CONFIG_I2C=y
CONFIG_SPI=y
CONFIG_FLASH=y
CONFIG_PWM=y
CONFIG_ADC=y
CONFIG_SENSOR=y
CONFIG_REGULATOR=y
CONFIG_LOG=y
CONFIG_LUMEN_BLINK_PERIOD_MS=500
CONFIG_LUMEN_LOW_BATT_MV=3400
CONFIG_LUMEN_LED_MAX_DUTY_PCT=80
"""

DIRTY_PRJ_CONF = PRJ_CONF.replace("CONFIG_LUMEN_BLINK_PERIOD_MS=500", "CONFIG_LUMEN_BLINK_PERIOD_MS=250")

DEFCONFIG = """CONFIG_SOC_LMC5240=y
CONFIG_GPIO=y
CONFIG_SERIAL=n
"""

APP_KCONFIG = """menu "Lumen"

config LUMEN_BLINK_PERIOD_MS
	int "Status LED blink period in milliseconds"
	default 1000
	range 100 5000

config LUMEN_LOW_BATT_MV
	int "Low-battery threshold in millivolts"
	default 3300
	range 3000 4000

config LUMEN_LED_MAX_DUTY_PCT
	int "Highest dimming duty the LED driver is given, in percent"
	default 60
	range 10 100

config LUMEN_ALS_POLL_MS
	int "Ambient light sensor poll interval in milliseconds"
	default 250
	range 50 2000

endmenu

source "Kconfig.zephyr"
"""

KCONFIG_ZEPHYR = {
    "GPIO": ("bool", "y"), "I2C": ("bool", "y"), "SPI": ("bool", "y"), "FLASH": ("bool", "y"), "PWM": ("bool", "y"),
    "ADC": ("bool", "y"), "SENSOR": ("bool", "y"), "REGULATOR": ("bool", "y"), "LOG": ("bool", "y"),
    "SERIAL": ("bool", "n"), "SOC_LMC5240": ("bool", "y"), "I2C_INIT_PRIORITY": ("int", "50"),
    "SENSOR_INIT_PRIORITY": ("int", "90"), "REGULATOR_FIXED_INIT_PRIORITY": ("int", "75"),
}

SOURCES = {
    "CMakeLists.txt": "cmake_minimum_required(VERSION 3.20.0)\nadd_subdirectory(drivers)\n",
    "app/CMakeLists.txt": ("cmake_minimum_required(VERSION 3.20.0)\nfind_package(Zephyr REQUIRED HINTS $ENV{ZEPHYR_BASE})\n"
                           "project(lumen)\ntarget_sources(app PRIVATE src/main.c src/led.c src/power.c src/sensors.c)\n"),
    "app/src/main.c": """#include <zephyr/kernel.h>
#include <zephyr/drivers/gpio.h>

#include "lumen.h"

static const struct gpio_dt_spec status_led = GPIO_DT_SPEC_GET(DT_NODELABEL(status_led), gpios);

int main(void)
{
	gpio_pin_configure_dt(&status_led, GPIO_OUTPUT_INACTIVE);
	led_init();
	power_init();
	sensors_init();
	while (true) {
		gpio_pin_toggle_dt(&status_led);
		k_msleep(CONFIG_LUMEN_BLINK_PERIOD_MS / 2);
	}
	return 0;
}
""",
    "app/src/lumen.h": """#pragma once

#include <stdbool.h>
#include <stdint.h>

int led_init(void);
int led_set_level(uint8_t percent);
int power_init(void);
bool power_battery_low(int32_t vbat_mv);
int sensors_init(void);
""",
    "app/src/led.c": """#include <zephyr/kernel.h>
#include <zephyr/drivers/gpio.h>
#include <zephyr/drivers/pwm.h>

#include "lumen.h"

#define LED_BOOST DT_NODELABEL(led_boost)

static const struct gpio_dt_spec boost_en = GPIO_DT_SPEC_GET(LED_BOOST, enable_gpios);
static const struct pwm_dt_spec boost_dim = PWM_DT_SPEC_GET(LED_BOOST);

int led_init(void)
{
	return gpio_pin_configure_dt(&boost_en, GPIO_OUTPUT_INACTIVE);
}

int led_set_level(uint8_t percent)
{
	uint32_t duty = MIN(percent, CONFIG_LUMEN_LED_MAX_DUTY_PCT);

	gpio_pin_set_dt(&boost_en, duty > 0);
	return pwm_set_pulse_dt(&boost_dim, boost_dim.period * duty / 100U);
}
""",
    "app/src/power.c": """#include <zephyr/kernel.h>
#include <zephyr/drivers/adc.h>

#include "lumen.h"

static const struct adc_dt_spec vbat_adc = ADC_DT_SPEC_GET(DT_NODELABEL(vbat));

int power_init(void)
{
	return adc_channel_setup_dt(&vbat_adc);
}

bool power_battery_low(int32_t vbat_mv)
{
	return vbat_mv < CONFIG_LUMEN_LOW_BATT_MV;
}
""",
    "app/src/sensors.c": """#include <zephyr/kernel.h>
#include <zephyr/drivers/sensor.h>

#include "lumen.h"

static const struct device *const als = DEVICE_DT_GET(DT_NODELABEL(als));
static const struct device *const imu = DEVICE_DT_GET(DT_NODELABEL(imu));

static void als_poll(struct k_work *work);
static K_WORK_DELAYABLE_DEFINE(als_work, als_poll);

static void als_poll(struct k_work *work)
{
	sensor_sample_fetch(als);
	k_work_schedule(&als_work, K_MSEC(CONFIG_LUMEN_ALS_POLL_MS));
}

int sensors_init(void)
{
	if (!device_is_ready(als) || !device_is_ready(imu)) {
		return -ENODEV;
	}
	return k_work_schedule(&als_work, K_NO_WAIT);
}
""",
    "drivers/CMakeLists.txt": "add_subdirectory(sensor)\nadd_subdirectory(charger)\nadd_subdirectory(led)\n",
    "drivers/sensor/fga210.c": "#define DT_DRV_COMPAT lumen_fga210\n\n#include <zephyr/drivers/sensor.h>\n\n#define FGA210_REG_VCELL 0x02\n#define FGA210_REG_SOC 0x04\n",
    "drivers/sensor/imx330.c": "#define DT_DRV_COMPAT lumen_imx330\n\n#include <zephyr/drivers/sensor.h>\n\n#define IMX330_REG_WHO_AM_I 0x0F\n#define IMX330_REG_CTRL1 0x20\n",
    "drivers/sensor/als17.c": "#define DT_DRV_COMPAT lumen_als17\n\n#include <zephyr/drivers/sensor.h>\n\n#define ALS17_REG_ID 0x12\n",
    "drivers/charger/chg4057.c": "#define DT_DRV_COMPAT lumen_chg4057\n\n#include <zephyr/drivers/charger.h>\n\n#define CHG4057_REG_CTRL 0x02\n#define CHG4057_REG_VBAT 0x04\n",
    "drivers/led/led_boost.c": "#define DT_DRV_COMPAT lumen_led_boost\n\n#include <zephyr/device.h>\n",
    "boards/lumen/board.yml": "board:\n  name: lumen\n  vendor: lumen\n  socs:\n    - name: lmc5240\n",
    "boards/lumen/Kconfig.lumen": "config BOARD_LUMEN\n\tselect SOC_LMC5240\n",
    "CLAUDE.md": "# Lumen firmware\n\nZephyr application for the Lumen bike light: `app/`, board `boards/lumen/`, drivers in `drivers/`.\n",
}

DRIVERS = {"lumen_fga210": "drivers/sensor/fga210.c", "lumen_imx330": "drivers/sensor/imx330.c",
           "lumen_als17": "drivers/sensor/als17.c", "lumen_chg4057": "drivers/charger/chg4057.c",
           "lumen_led_boost": "drivers/led/led_boost.c"}
CONSUMERS = {"status_led": ["app/src/main.c"], "led_boost": ["app/src/led.c"], "vbat": ["app/src/power.c"],
             "als": ["app/src/sensors.c"], "imu": ["app/src/sensors.c"]}
TUS = ["app/src/main.c", "app/src/led.c", "app/src/power.c", "app/src/sensors.c", "drivers/sensor/fga210.c",
       "drivers/sensor/imx330.c", "drivers/sensor/als17.c", "drivers/charger/chg4057.c", "drivers/led/led_boost.c"]

SOC = {
    "gpio0": ("/soc/gpio@50000000", "nordic,nrf-gpio", 0x50000000, 0x200, "GPIO0"),
    "gpio1": ("/soc/gpio@50000300", "nordic,nrf-gpio", 0x50000300, 0x200, "GPIO1"),
    "gpio2": ("/soc/gpio@50000600", "nordic,nrf-gpio", 0x50000600, 0x200, "GPIO2"),
    "gpiote0": ("/soc/gpiote@40006000", "nordic,nrf-gpiote", 0x40006000, 0x1000, "GPIOTE0"),
    "spi0": ("/soc/spi@40003000", "nordic,nrf-spim", 0x40003000, 0x1000, "SPIM0"),
    "i2c1": ("/soc/i2c@40004000", "nordic,nrf-twim", 0x40004000, 0x1000, "TWIM1"),
    "i2c0": ("/soc/i2c@40005000", "nordic,nrf-twim", 0x40005000, 0x1000, "TWIM0"),
    "adc": ("/soc/adc@40007000", "nordic,nrf-saadc", 0x40007000, 0x1000, "SAADC"),
    "pwm0": ("/soc/pwm@4001c000", "nordic,nrf-pwm", 0x4001C000, 0x1000, "PWM0"),
}
SOC_DISABLED = ("i2c0",)

DT_NODES = [
    ("/buttons", [], ["gpio-keys"], "/", "board", None),
    ("/buttons/btn_0", ["btn0"], [], "/buttons", "board", "btn0"),
    ("/leds", [], ["gpio-leds"], "/", "board", None),
    ("/leds/led_0", ["status_led"], [], "/leds", "board", "status_led"),
    ("/regulator-sns", ["sns_switch"], ["regulator-fixed"], "/", "board", "sns_switch"),
    ("/led-boost", ["led_boost"], ["lumen,led-boost"], "/", "board", "led_boost"),
    ("/vbat", ["vbat"], ["voltage-divider"], "/", "board", "vbat"),
    ("/ntc", ["ntc"], ["lumen,ntc-divider"], "/", "overlay", "ntc"),
    ("/soc/i2c@40004000/charger@6b", ["charger"], ["lumen,chg4057"], "/soc/i2c@40004000", "board", "charger"),
    ("/soc/i2c@40004000/fuel-gauge@36", ["fuel_gauge"], ["lumen,fga210"], "/soc/i2c@40004000", "board", "fuel_gauge"),
    ("/soc/i2c@40004000/imu@19", ["imu"], ["lumen,imx330"], "/soc/i2c@40004000", "board", "imu"),
    ("/soc/i2c@40004000/als@29", ["als"], ["lumen,als17"], "/soc/i2c@40004000", "overlay", "als"),
    ("/soc/spi@40003000/flash@0", ["flash0"], ["jedec,spi-nor"], "/soc/spi@40003000", "board", "flash0"),
    ("/soc/spi@40003000/flash@0/partitions", [], ["fixed-partitions"], "/soc/spi@40003000/flash@0", "board", None),
    ("/soc/spi@40003000/flash@0/partitions/partition@0", ["storage_partition"], [],
     "/soc/spi@40003000/flash@0/partitions", "board", "storage_partition"),
    ("/soc/spi@40003000/flash@0/partitions/partition@10000", ["logs_partition"], [],
     "/soc/spi@40003000/flash@0/partitions", "board", "logs_partition"),
]

DT_PROPS = {
    "sns_switch": {"regulator-name": "3v3_sns", "startup-delay-us": 2000},
    "led_boost": {"max-current-microamp": 300000},
    "vbat": {"output-ohms": 1000000, "full-ohms": 2000000},
    "ntc": {"pullup-ohms": 10000, "nominal-ohms": 10000, "beta": 3435},
    "charger": {"reg": [0x6B], "constant-charge-current-microamp": 500000, "constant-charge-voltage-max-microvolt": 4350000},
    "fuel_gauge": {"reg": [0x36], "design-capacity-mah": 1200},
    "imu": {"reg": [0x19], "odr-hz": 100},
    "als": {"reg": [0x29], "integration-time-ms": 100},
    "flash0": {"reg": [0], "spi-max-frequency": 32000000, "size": 33554432, "jedec-id": [0xA5, 0x40, 0x16],
               "t-enter-dpd": 3000, "t-exit-dpd": 30000},
    "storage_partition": {"label": "storage", "reg": [0x0, 0x10000]},
    "logs_partition": {"label": "logs", "reg": [0x10000, 0x70000]},
    "i2c1": {"clock-frequency": 400000},
}
DIRTY_PROPS = {("sns_switch", "startup-delay-us"): 6000}
PHANDLE_PROPS = {"imu": {"vin-supply": "sns_switch"}, "als": {"vin-supply": "sns_switch"},
                 "led_boost": {"pwms": "pwm0"}, "vbat": {"io-channels": "adc"}, "ntc": {"io-channels": "adc"},
                 "gpio0": {"gpiote-instance": "gpiote0"}, "gpio1": {"gpiote-instance": "gpiote0"}}

DT_USES = [
    ("P0.26", "i2c1", "pinctrl", "pinctrl-0", "TWIM_SCL", None),
    ("P0.27", "i2c1", "pinctrl", "pinctrl-0", "TWIM_SDA", None),
    ("P0.19", "spi0", "pinctrl", "pinctrl-0", "SPIM_SCK", None),
    ("P0.20", "spi0", "pinctrl", "pinctrl-0", "SPIM_MOSI", None),
    ("P0.21", "spi0", "pinctrl", "pinctrl-0", "SPIM_MISO", None),
    ("P1.08", "pwm0", "pinctrl", "pinctrl-0", "PWM_OUT0", None),
    ("P0.17", "spi0", "gpio", "cs-gpios", None, "ACTIVE_LOW"),
    ("P0.04", "charger", "gpio", "int-gpios", None, "ACTIVE_LOW"),
    ("P0.05", "fuel_gauge", "gpio", "alert-gpios", None, "ACTIVE_LOW"),
    ("P2.04", "imu", "gpio", "int1-gpios", None, "ACTIVE_HIGH"),
    ("P1.02", "als", "gpio", "int-gpios", None, "ACTIVE_LOW"),
    ("P0.30", "sns_switch", "gpio", "enable-gpios", None, "ACTIVE_HIGH"),
    ("P1.07", "led_boost", "gpio", "enable-gpios", None, "ACTIVE_HIGH"),
    ("P0.11", "btn0", "gpio", "gpios", None, "ACTIVE_LOW|PULL_UP"),
    ("P0.13", "status_led", "gpio", "gpios", None, "ACTIVE_LOW"),
    ("P2.06", "zephyr,user", "gpio", "usb-det-gpios", None, "ACTIVE_HIGH"),
]
INTERRUPT_PROPS = ("int-gpios", "alert-gpios", "int1-gpios")

AIN = {"AIN0": "P0.02", "AIN1": "P0.03", "AIN2": "P0.04", "AIN3": "P0.05", "AIN4": "P0.28", "AIN5": "P0.29",
       "AIN6": "P0.30", "AIN7": "P0.31"}
GPIOTE_PORTS = ("P0", "P1")
