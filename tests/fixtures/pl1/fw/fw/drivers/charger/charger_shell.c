#include <zephyr/shell.h>
#include <zephyr/logging/log.h>
#include <drivers/charger.h>

LOG_MODULE_REGISTER(charger_shell);

static int cmd_charger_status(const struct shell *sh, size_t argc, char **argv)
{
	const struct device *dev = device_get_binding("charger");
	uint8_t status = 0U;

	LOG_DBG("charger status");
	if (dev == NULL) {
		return -19;
	}
	(void)charger_get_status(dev, &status);
	return shell_print_value(sh, status);
}

static int cmd_charger_current(const struct shell *sh, size_t argc, char **argv)
{
	const struct device *dev = device_get_binding("charger");

	LOG_DBG("charger current");
	if (dev == NULL) {
		return -19;
	}
	return charger_set_current(dev, 500000U);
}

SHELL_STATIC_SUBCMD_SET_CREATE(sub_charger,
	SHELL_CMD_ARG(status, NULL, "Read the charger status", cmd_charger_status, 1, 0),
	SHELL_CMD_ARG(current, NULL, "Set the charge current", cmd_charger_current, 1, 0),
	SHELL_SUBCMD_SET_END);

SHELL_CMD_REGISTER(charger, &sub_charger, "Charger commands", NULL);
