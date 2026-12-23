// SPDX-License-Identifier: GPL-2.0-or-later
/*
 * HP OMEN / Victus WMI multicolor keyboard RGB backlight companion driver
 *
 * Extracted from hp-wmi-omen-1.0 so that 4-zone and single-zone keyboard RGB
 * LED sysfs nodes (/sys/class/leds/hp::kbd_zoned_backlight-*) can be used
 * alongside hp-wmi-extended without modifying or conflicting with it.
 *
 * Coordinates WMI calls with hp-wmi-extended's exported hp_wmi_mutex via
 * __symbol_get() when available, falling back to a local mutex otherwise.
 */

#define pr_fmt(fmt) KBUILD_MODNAME ": " fmt

#include <linux/acpi.h>
#if __has_include(<linux/array_size.h>)
#include <linux/array_size.h>
#endif
#if __has_include(<linux/cleanup.h>)
#include <linux/cleanup.h>
#else
static inline void _hp_rgb_mutex_cleanup(struct mutex **m)
{
	if (*m)
		mutex_unlock(*m);
}
#define _hp_rgb_var2(pfx, line) pfx##line
#define _hp_rgb_var(pfx, line) _hp_rgb_var2(pfx, line)
#define guard(name) _guard_##name
#define _guard_mutex(m)                                                                \
	struct mutex *_hp_rgb_var(_m_, __LINE__)                                       \
		__attribute__((__cleanup__(_hp_rgb_mutex_cleanup))) =                  \
			(mutex_lock(m), (m))
#endif
#include <linux/delay.h>
#include <linux/init.h>
#include <linux/kernel.h>
#include <linux/led-class-multicolor.h>
#include <linux/leds.h>
#include <linux/minmax.h>
#include <linux/module.h>
#include <linux/mutex.h>
#include <linux/platform_device.h>
#include <linux/pm.h>
#include <linux/slab.h>
#include <linux/string.h>
#include <linux/types.h>
#include <linux/wmi.h>

#if !IS_ENABLED(CONFIG_LEDS_CLASS_MULTICOLOR)
#error "CONFIG_LEDS_CLASS_MULTICOLOR is required for hp-wmi-rgb"
#endif

MODULE_AUTHOR("OMEN Linux Community");
MODULE_DESCRIPTION("HP OMEN/Victus WMI multicolor keyboard RGB backlight companion driver");
MODULE_LICENSE("GPL");
MODULE_VERSION("1.0.0");
MODULE_SOFTDEP("pre: hp_wmi led_class_multicolor");

#define HPWMI_BIOS_GUID "5FB7F034-2C63-45E9-BE91-3D44E2C707E4"

#define HP_COLOR_TABLE_PADDING 25
#define HP_KBD_MAX_ZONES 4
#define HP_KBD_NUM_CHANNELS 3

#define zero_if_sup(tmp) (zero_insize_support ? 0 : sizeof(tmp))

enum hp_keyboard_type {
	HP_KEYBOARD_TYPE_NOBACKLIGHT = 0x0,
	HP_KEYBOARD_TYPE_FOURZONE_WITH_NUMPAD = 0x1,
	HP_KEYBOARD_TYPE_FOURZONE_WITHOUT_NUMPAD = 0x2,
	HP_KEYBOARD_TYPE_RGB_PER_KEY = 0x3,
	HP_KEYBOARD_TYPE_SINGLEZONE_WITH_NUMPAD = 0x4,
	HP_KEYBOARD_TYPE_SINGLEZONE_WITHOUT_NUMPAD = 0x5,
};

struct bios_args {
	u32 signature;
	u32 command;
	u32 commandtype;
	u32 datasize;
	u8 data[];
};

struct bios_return {
	u32 sigpass;
	u32 return_code;
};

enum hp_wmi_commandtype {
	HPWMI_HARDWARE_QUERY = 0x04,
};

enum hp_wmi_gm_commandtype {
	HPWMI_GET_KEYBOARD_TYPE_QUERY = 0x2b,
};

enum hp_wmi_backlight_commandtype {
	HPWMI_BACKLIGHT_COLOR_GET_QUERY = 0x02,
	HPWMI_BACKLIGHT_COLOR_SET_QUERY = 0x03,
	HPWMI_BACKLIGHT_BRIGHTNESS_GET_QUERY = 0x04,
	HPWMI_BACKLIGHT_BRIGHTNESS_SET_QUERY = 0x05,
	HPWMI_BACKLIGHT_SET_OFF_QUERY = 0x64,
	HPWMI_BACKLIGHT_SET_ON_QUERY = 0xE4,
};

enum hp_wmi_command {
	HPWMI_READ = 0x01,
	HPWMI_GM = 0x20008,
	HPWMI_BACKLIGHT = 0x20009,
};

enum hp_return_value {
	HPWMI_RET_UNKNOWN_COMMAND = 0x03,
	HPWMI_RET_UNKNOWN_CMDTYPE = 0x04,
	HPWMI_RET_INVALID_PARAMETERS = 0x05,
};

struct hp_kbd_led_priv {
	int zone;			     /* Zone index (0-3) */
	enum led_brightness last_brightness; /* Brightness before turning off */
};

struct hp_mc_leds {
	struct led_classdev_mc devices[HP_KBD_MAX_ZONES];
	struct hp_kbd_led_priv priv[HP_KBD_MAX_ZONES];
	int num_zones;
	struct mutex lock;
};

/* Zone naming for 4-zone keyboards (HP OMEN) */
static const char *const hp_zone_names_4[] = {
	[0] = "zoned_backlight-right",
	[1] = "zoned_backlight-center",
	[2] = "zoned_backlight-left",
	[3] = "zoned_backlight-wasd",
};

static struct hp_mc_leds hp_multicolor_leds;
static struct platform_device *hp_wmi_rgb_pdev;
static bool zero_insize_support;

/* Shared WMI mutex coordination with hp-wmi-extended */
static DEFINE_MUTEX(local_wmi_mutex);
static struct mutex *ext_wmi_mutex;
static struct mutex *active_wmi_mutex = &local_wmi_mutex;

/* Map output size to the corresponding WMI method id */
static inline int encode_outsize_for_pvsz(int outsize)
{
	if (outsize > 4096)
		return -EINVAL;
	if (outsize > 1024)
		return 5;
	if (outsize > 128)
		return 4;
	if (outsize > 4)
		return 3;
	if (outsize > 0)
		return 2;
	return 1;
}

static int hp_rgb_wmi_query(int query, enum hp_wmi_command command,
			    void *buffer, int insize, int outsize)
{
	struct acpi_buffer input, output = { ACPI_ALLOCATE_BUFFER, NULL };
	struct bios_return *bios_return;
	union acpi_object *obj = NULL;
	struct bios_args *args = NULL;
	int mid, actual_outsize;
	size_t bios_args_size;
	int ret;

	mid = encode_outsize_for_pvsz(outsize);
	if (WARN_ON(mid < 0))
		return mid;

	bios_args_size = struct_size(args, data, insize);
	bios_args_size = max_t(size_t, bios_args_size, 512);
	args = kzalloc(bios_args_size, GFP_KERNEL);
	if (!args)
		return -ENOMEM;

	input.length = bios_args_size;
	input.pointer = args;

	args->signature = 0x55434553;
	args->command = command;
	args->commandtype = query;
	args->datasize = insize;
	if (insize > 0)
		memcpy(args->data, buffer, flex_array_size(args, data, insize));

	mutex_lock(active_wmi_mutex);
	ret = wmi_evaluate_method(HPWMI_BIOS_GUID, 0, mid, &input, &output);
	mutex_unlock(active_wmi_mutex);

	obj = output.pointer;
	if (ret)
		goto out_free;

	if (!obj) {
		ret = -EINVAL;
		goto out_free;
	}

	if (obj->type != ACPI_TYPE_BUFFER) {
		pr_warn("query 0x%x returned an invalid object type 0x%x\n",
			query, obj->type);
		ret = -EINVAL;
		goto out_free;
	}

	if (!obj->buffer.pointer || obj->buffer.length < sizeof(*bios_return)) {
		pr_warn("query 0x%x returned invalid buffer (ptr=%p len=%u)\n",
			query, obj->buffer.pointer, obj->buffer.length);
		ret = -EINVAL;
		goto out_free;
	}

	bios_return = (struct bios_return *)obj->buffer.pointer;
	ret = bios_return->return_code;
	if (ret) {
		if (ret != HPWMI_RET_UNKNOWN_COMMAND &&
		    ret != HPWMI_RET_UNKNOWN_CMDTYPE)
			pr_warn("query 0x%x returned error 0x%x\n", query, ret);
		goto out_free;
	}

	/* Ignore output data of zero size */
	if (!outsize)
		goto out_free;

	actual_outsize = min_t(u32, outsize,
			       obj->buffer.length - sizeof(*bios_return));
	memcpy(buffer, obj->buffer.pointer + sizeof(*bios_return),
	       actual_outsize);
	memset(buffer + actual_outsize, 0, outsize - actual_outsize);

out_free:
	kfree(obj);
	kfree(args);
	return ret;
}

static struct hp_kbd_led_priv *hp_led_get_priv(struct led_classdev *led_cdev)
{
	struct led_classdev_mc *mc_cdev = lcdev_to_mccdev(led_cdev);
	int zone = mc_cdev - hp_multicolor_leds.devices;

	return &hp_multicolor_leds.priv[zone];
}

static int hp_kbd_backlight_set_rgb_color(int zone, int red, int green, int blue)
{
	u8 color_table[128];
	int ret;
	int off;

	ret = hp_rgb_wmi_query(HPWMI_BACKLIGHT_COLOR_GET_QUERY, HPWMI_BACKLIGHT,
			       color_table, zero_if_sup(color_table),
			       sizeof(color_table));
	if (ret)
		return ret;

	off = HP_COLOR_TABLE_PADDING + zone * HP_KBD_NUM_CHANNELS;
	color_table[off] = red;
	color_table[off + 1] = green;
	color_table[off + 2] = blue;

	ret = hp_rgb_wmi_query(HPWMI_BACKLIGHT_COLOR_SET_QUERY, HPWMI_BACKLIGHT,
			       color_table, sizeof(color_table),
			       sizeof(color_table));
	if (ret < 0)
		return ret;
	if (ret)
		return -EINVAL;

	return 0;
}

static int hp_kbd_backlight_restore_rgb_colors(int skip_zone)
{
	u8 color_table[128];
	int zone, ret;

	if (!hp_multicolor_leds.num_zones)
		return 0;

	ret = hp_rgb_wmi_query(HPWMI_BACKLIGHT_COLOR_GET_QUERY, HPWMI_BACKLIGHT,
			       color_table, zero_if_sup(color_table),
			       sizeof(color_table));
	if (ret)
		return ret;

	for (zone = 0; zone < hp_multicolor_leds.num_zones; zone++) {
		struct led_classdev_mc *mc_dev = &hp_multicolor_leds.devices[zone];
		int off = HP_COLOR_TABLE_PADDING + zone * HP_KBD_NUM_CHANNELS;

		if (zone == skip_zone || !mc_dev->led_cdev.name)
			continue;

		led_mc_calc_color_components(mc_dev, mc_dev->led_cdev.brightness);
		color_table[off] = mc_dev->subled_info[0].brightness;
		color_table[off + 1] = mc_dev->subled_info[1].brightness;
		color_table[off + 2] = mc_dev->subled_info[2].brightness;
	}

	ret = hp_rgb_wmi_query(HPWMI_BACKLIGHT_COLOR_SET_QUERY, HPWMI_BACKLIGHT,
			       color_table, sizeof(color_table),
			       sizeof(color_table));
	if (ret < 0)
		return ret;

	return ret ? -EINVAL : 0;
}

static bool hp_kbd_backlight_is_on(void)
{
	u8 val = 0;
	int ret;

	ret = hp_rgb_wmi_query(HPWMI_BACKLIGHT_BRIGHTNESS_GET_QUERY,
			       HPWMI_BACKLIGHT, &val, sizeof(val), sizeof(val));
	if (ret)
		return false;

	return val == HPWMI_BACKLIGHT_SET_ON_QUERY;
}

static int hp_kbd_set_brightness(struct led_classdev *led_cdev,
				 enum led_brightness brightness)
{
	struct hp_kbd_led_priv *priv = hp_led_get_priv(led_cdev);
	struct led_classdev_mc *mc_cdev;
	int red, green, blue;
	int i, ret;

	guard(mutex)(&hp_multicolor_leds.lock);

	if (hp_multicolor_leds.num_zones == 1) {
		if (brightness == LED_OFF) {
			u8 data = HPWMI_BACKLIGHT_SET_OFF_QUERY;

			ret = hp_rgb_wmi_query(HPWMI_BACKLIGHT_BRIGHTNESS_SET_QUERY,
					       HPWMI_BACKLIGHT, &data,
					       sizeof(data), sizeof(data));
			if (ret)
				return ret;

			return 0;
		}
	} else {
		if (brightness == LED_OFF) {
			bool other_zones_active = false;

			/*
			 * On multi-zone keyboards, turning off one zone must not
			 * turn off the hardware backlight if other zones are still
			 * active. Dim this specific zone to black (0, 0, 0).
			 */
			mc_cdev = lcdev_to_mccdev(led_cdev);
			led_mc_calc_color_components(mc_cdev, brightness);
			ret = hp_kbd_backlight_set_rgb_color(priv->zone, 0, 0, 0);
			if (ret)
				return ret;

			for (i = 0; i < hp_multicolor_leds.num_zones; i++) {
				if (i != priv->zone &&
				    hp_multicolor_leds.devices[i].led_cdev.brightness > LED_OFF) {
					other_zones_active = true;
					break;
				}
			}

			if (!other_zones_active) {
				u8 data = HPWMI_BACKLIGHT_SET_OFF_QUERY;

				hp_rgb_wmi_query(HPWMI_BACKLIGHT_BRIGHTNESS_SET_QUERY,
						 HPWMI_BACKLIGHT, &data,
						 sizeof(data), sizeof(data));
			}
			return 0;
		}
	}

	if (brightness > LED_OFF)
		priv->last_brightness = brightness;

	if (!hp_kbd_backlight_is_on()) {
		u8 data = HPWMI_BACKLIGHT_SET_ON_QUERY;

		ret = hp_rgb_wmi_query(HPWMI_BACKLIGHT_BRIGHTNESS_SET_QUERY,
				       HPWMI_BACKLIGHT, &data, sizeof(data),
				       sizeof(data));
		if (ret)
			return ret;

		/*
		 * Turning the backlight on via WMI turns on all zones. Rewrite
		 * the full color table in one pass so all zones match software state.
		 */
		if (hp_multicolor_leds.num_zones > 1)
			return hp_kbd_backlight_restore_rgb_colors(-1);
	}

	mc_cdev = lcdev_to_mccdev(led_cdev);
	led_mc_calc_color_components(mc_cdev, brightness);

	red = mc_cdev->subled_info[0].brightness;
	green = mc_cdev->subled_info[1].brightness;
	blue = mc_cdev->subled_info[2].brightness;

	return hp_kbd_backlight_set_rgb_color(priv->zone, red, green, blue);
}

static void hp_kbd_backlight_resume(void)
{
	u8 data_off = HPWMI_BACKLIGHT_SET_OFF_QUERY;
	u8 data_on = HPWMI_BACKLIGHT_SET_ON_QUERY;
	bool any_zone_active = false;
	int i, ret;

	if (!hp_multicolor_leds.num_zones)
		return;

	guard(mutex)(&hp_multicolor_leds.lock);

	for (i = 0; i < hp_multicolor_leds.num_zones; i++) {
		if (hp_multicolor_leds.devices[i].led_cdev.brightness > LED_OFF) {
			any_zone_active = true;
			break;
		}
	}

	if (!any_zone_active)
		return;

	usleep_range(10000, 20000);

	/*
	 * Force an OFF -> ON transition so the EC lighting controller IC
	 * re-latches even if the EC status register still reports 0xE4.
	 */
	hp_rgb_wmi_query(HPWMI_BACKLIGHT_BRIGHTNESS_SET_QUERY, HPWMI_BACKLIGHT,
			 &data_off, sizeof(data_off), sizeof(data_off));
	usleep_range(5000, 10000);
	ret = hp_rgb_wmi_query(HPWMI_BACKLIGHT_BRIGHTNESS_SET_QUERY,
			       HPWMI_BACKLIGHT, &data_on, sizeof(data_on),
			       sizeof(data_on));
	if (ret)
		pr_warn("Failed to re-arm keyboard backlight on resume: %d\n", ret);

	hp_kbd_backlight_restore_rgb_colors(-1);
}

static int __init hp_mc_leds_register(struct device *dev, int num_zones)
{
	u8 color_table[128];
	int ret;
	int zone;

	ret = hp_rgb_wmi_query(HPWMI_BACKLIGHT_COLOR_GET_QUERY, HPWMI_BACKLIGHT,
			       color_table, zero_if_sup(color_table),
			       sizeof(color_table));
	if (ret)
		return ret;

	mutex_init(&hp_multicolor_leds.lock);
	hp_multicolor_leds.num_zones = num_zones;

	for (zone = 0; zone < num_zones; zone++) {
		struct led_classdev_mc *multicolor_led_dev;
		struct led_classdev *led_cdev;
		struct mc_subled *mc_subled_info;
		struct hp_kbd_led_priv *priv;
		int i;

		multicolor_led_dev = &hp_multicolor_leds.devices[zone];
		led_cdev = &multicolor_led_dev->led_cdev;
		priv = &hp_multicolor_leds.priv[zone];

		if (num_zones == 1)
			led_cdev->name = devm_kasprintf(dev, GFP_KERNEL,
							"hp::kbd_backlight");
		else if (num_zones == 4 && zone < ARRAY_SIZE(hp_zone_names_4))
			led_cdev->name = devm_kasprintf(dev, GFP_KERNEL,
							"hp::kbd_%s",
							hp_zone_names_4[zone]);
		else if (num_zones > 1)
			led_cdev->name = devm_kasprintf(dev, GFP_KERNEL,
							"hp::kbd_zoned_backlight-%d",
							zone);

		if (!led_cdev->name)
			return -ENOMEM;

		led_cdev->brightness = hp_kbd_backlight_is_on() ? LED_FULL : LED_OFF;
		led_cdev->max_brightness = LED_FULL;
		led_cdev->brightness_set_blocking = hp_kbd_set_brightness;
		led_cdev->flags = LED_RETAIN_AT_SHUTDOWN;

		mc_subled_info = devm_kzalloc(dev,
					      sizeof(*mc_subled_info) * HP_KBD_NUM_CHANNELS,
					      GFP_KERNEL);
		if (!mc_subled_info)
			return -ENOMEM;

		mc_subled_info[0].color_index = LED_COLOR_ID_RED;
		mc_subled_info[1].color_index = LED_COLOR_ID_GREEN;
		mc_subled_info[2].color_index = LED_COLOR_ID_BLUE;

		for (i = 0; i < HP_KBD_NUM_CHANNELS; i++) {
			int off = HP_COLOR_TABLE_PADDING + zone * HP_KBD_NUM_CHANNELS + i;

			mc_subled_info[i].channel = zone * HP_KBD_NUM_CHANNELS + i;
			mc_subled_info[i].intensity = color_table[off];
			mc_subled_info[i].brightness = color_table[off];
		}

		multicolor_led_dev->subled_info = mc_subled_info;
		multicolor_led_dev->num_colors = HP_KBD_NUM_CHANNELS;

		ret = devm_led_classdev_multicolor_register(dev, multicolor_led_dev);
		if (ret) {
			dev_err(dev, "Failed to register multicolor RGB backlight zone %d: %d\n",
				zone, ret);
			return ret;
		}

		priv->zone = zone;
		priv->last_brightness = LED_FULL;
	}

	pr_info("Registered %d multicolor keyboard RGB LED zone(s)\n", num_zones);
	return 0;
}

static int __init hp_kbd_rgb_setup(struct device *dev)
{
	u8 keyboard_type = 0;
	int ret;

	ret = hp_rgb_wmi_query(HPWMI_GET_KEYBOARD_TYPE_QUERY, HPWMI_GM,
			       &keyboard_type, sizeof(keyboard_type),
			       sizeof(keyboard_type));
	if (ret)
		return ret;

	switch (keyboard_type) {
	case HP_KEYBOARD_TYPE_FOURZONE_WITH_NUMPAD:
	case HP_KEYBOARD_TYPE_FOURZONE_WITHOUT_NUMPAD:
		return hp_mc_leds_register(dev, 4);
	case HP_KEYBOARD_TYPE_SINGLEZONE_WITH_NUMPAD:
	case HP_KEYBOARD_TYPE_SINGLEZONE_WITHOUT_NUMPAD:
		return hp_mc_leds_register(dev, 1);
	default:
		pr_info("Unsupported keyboard type 0x%x for zoned RGB backlight\n",
			keyboard_type);
		return -ENODEV;
	}
}

static int __init hp_wmi_rgb_probe(struct platform_device *pdev)
{
	return hp_kbd_rgb_setup(&pdev->dev);
}

static int hp_wmi_rgb_resume(struct device *dev)
{
	hp_kbd_backlight_resume();
	return 0;
}

static DEFINE_SIMPLE_DEV_PM_OPS(hp_wmi_rgb_pm_ops, NULL, hp_wmi_rgb_resume);

static struct platform_driver hp_wmi_rgb_driver = {
	.driver = {
		.name = "hp-wmi-rgb",
		.pm = pm_sleep_ptr(&hp_wmi_rgb_pm_ops),
	},
};

static int __init hp_wmi_rgb_init(void)
{
	int err, tmp = 0;

	if (!wmi_has_guid(HPWMI_BIOS_GUID))
		return -ENODEV;

	ext_wmi_mutex = __symbol_get("hp_wmi_mutex");
	if (ext_wmi_mutex) {
		active_wmi_mutex = ext_wmi_mutex;
		pr_info("Using shared hp_wmi_mutex from hp-wmi\n");
	} else {
		pr_info("hp_wmi_mutex not found; using local WMI mutex\n");
	}

	if (hp_rgb_wmi_query(HPWMI_HARDWARE_QUERY, HPWMI_READ, &tmp,
			     sizeof(tmp), sizeof(tmp)) == HPWMI_RET_INVALID_PARAMETERS)
		zero_insize_support = true;

	hp_wmi_rgb_pdev = platform_device_register_simple("hp-wmi-rgb",
							  PLATFORM_DEVID_NONE,
							  NULL, 0);
	if (IS_ERR(hp_wmi_rgb_pdev)) {
		err = PTR_ERR(hp_wmi_rgb_pdev);
		hp_wmi_rgb_pdev = NULL;
		goto err_put_mutex;
	}

	err = platform_driver_probe(&hp_wmi_rgb_driver, hp_wmi_rgb_probe);
	if (err)
		goto err_unregister_device;

	return 0;

err_unregister_device:
	platform_device_unregister(hp_wmi_rgb_pdev);
	hp_wmi_rgb_pdev = NULL;
err_put_mutex:
	if (ext_wmi_mutex) {
		symbol_put_addr(ext_wmi_mutex);
		ext_wmi_mutex = NULL;
		active_wmi_mutex = &local_wmi_mutex;
	}
	return err;
}
module_init(hp_wmi_rgb_init);

static void __exit hp_wmi_rgb_exit(void)
{
	if (hp_wmi_rgb_pdev) {
		platform_device_unregister(hp_wmi_rgb_pdev);
		hp_wmi_rgb_pdev = NULL;
	}
	platform_driver_unregister(&hp_wmi_rgb_driver);

	if (ext_wmi_mutex) {
		symbol_put_addr(ext_wmi_mutex);
		ext_wmi_mutex = NULL;
		active_wmi_mutex = &local_wmi_mutex;
	}
}
module_exit(hp_wmi_rgb_exit);
