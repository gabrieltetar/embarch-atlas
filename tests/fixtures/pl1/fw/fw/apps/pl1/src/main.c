#include <zephyr/logging/log.h>
#include <pl1.h>

LOG_MODULE_REGISTER(main);

int main(void)
{
	LOG_INF("pl1 start");
	pl1_sm_run();
	return 0;
}
