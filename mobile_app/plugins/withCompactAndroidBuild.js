/**
 * Keep internal preview APKs compact (~48 MB instead of ~118 MB) by targeting
 * arm64-v8a only (modern physical Android devices) instead of bundling x86,
 * x86_64, and armeabi-v7a. Production AAB builds keep arm64-v8a,armeabi-v7a.
 */
const { withGradleProperties } = require('@expo/config-plugins');

function setProp(props, key, value) {
  const existing = props.find((item) => item.type === 'property' && item.key === key);
  if (existing) {
    existing.value = value;
  } else {
    props.push({ type: 'property', key, value });
  }
}

function withCompactAndroidBuild(config) {
  return withGradleProperties(config, (config) => {
    const isProduction = process.env.EAS_BUILD_PROFILE === 'production';
    setProp(
      config.modResults,
      'reactNativeArchitectures',
      isProduction ? 'arm64-v8a,armeabi-v7a' : 'arm64-v8a',
    );
    return config;
  });
}

module.exports = withCompactAndroidBuild;
