import { useState, useEffect } from 'react';
import { Box, Typography, Card, CardContent, TextField, Button, FormControlLabel, Checkbox, Grid, Divider, Tab, Tabs, CircularProgress, Alert, Autocomplete, MenuItem } from '@mui/material';
import { Timeline as TimelineIcon, Insights as InsightsIcon, BarChart as BarChartIcon } from '@mui/icons-material';
import { XAxis, YAxis, CartesianGrid, Tooltip, Legend, ResponsiveContainer, AreaChart, Area } from 'recharts';
import { runBacktest, getModels, getAnalysts } from '../utils/api';

const formatNumber = (value, suffix = '') => (value == null ? 'n/a' : `${value.toFixed(2)}${suffix}`);

export default function Backtest() {
  const [tickers, setTickers] = useState('');
  const [startDate, setStartDate] = useState('');
  const [endDate, setEndDate] = useState('');
  const [initialCapital, setInitialCapital] = useState(100000);
  const [marginRequirement, setMarginRequirement] = useState(0.5);
  const [isCrypto, setIsCrypto] = useState(false);
  const [models, setModels] = useState([]);
  const [analysts, setAnalysts] = useState([]);
  const [modelName, setModelName] = useState('');
  const [selectedAnalysts, setSelectedAnalysts] = useState([]);
  const [isRunning, setIsRunning] = useState(false);
  const [error, setError] = useState(null);
  const [results, setResults] = useState(null);
  const [activeTab, setActiveTab] = useState(0);

  useEffect(() => {
    Promise.all([getModels(), getAnalysts()])
      .then(([modelData, analystData]) => {
        setModels(modelData.models.map(([label, value]) => ({ label, value })));
        setAnalysts(analystData.analysts.map(([label, value]) => ({ label, value })));
      })
      .catch(() => setError('Could not reach the API server. Start it with: poetry run python webui.py --api'));
  }, []);

  const handleRunBacktest = async () => {
    setIsRunning(true);
    setError(null);

    try {
      const data = await runBacktest({
        tickers: tickers.split(',').map(t => t.trim()).filter(Boolean).join(','),
        startDate,
        endDate,
        modelName,
        selectedAnalysts: selectedAnalysts.map(a => a.value),
        initialCapital,
        marginRequirement,
        isCrypto,
      });
      if (!data.performance || data.performance.length === 0) {
        throw new Error('The backtest returned no data. Check the API server log.');
      }
      const firstValue = data.performance[0]['Portfolio Value'];
      const lastValue = data.performance[data.performance.length - 1]['Portfolio Value'];
      setResults({
        performance: data.performance.map(row => ({ date: row.Date.slice(0, 10), portfolio: row['Portfolio Value'] })),
        stats: {
          totalReturn: (lastValue / firstValue - 1) * 100,
          sharpeRatio: data.metrics.sharpe_ratio,
          sortinoRatio: data.metrics.sortino_ratio,
          maxDrawdown: data.metrics.max_drawdown,
        },
      });
    } catch (err) {
      setError(err.response?.data?.error || err.message);
    } finally {
      setIsRunning(false);
    }
  };

  const handleChangeTab = (event, newValue) => {
    setActiveTab(newValue);
  };

  return (
    <Box>
      <Typography variant="h4" component="h1" gutterBottom>
        Backtest
      </Typography>
      
      {!results ? (
        <Card>
          <CardContent>
            <Typography variant="h6" gutterBottom>
              Backtest Configuration
            </Typography>
            
            <Grid container spacing={3}>
              <Grid item xs={12} md={6}>
                <TextField
                  label="Ticker Symbols"
                  fullWidth
                  margin="normal"
                  placeholder="AAPL, MSFT, GOOGL"
                  value={tickers}
                  onChange={(e) => setTickers(e.target.value)}
                  helperText="Enter comma-separated ticker symbols"
                />
                
                <Box sx={{ display: 'flex', gap: 2 }}>
                  <TextField
                    label="Start Date"
                    type="date"
                    fullWidth
                    margin="normal"
                    InputLabelProps={{ shrink: true }}
                    value={startDate}
                    onChange={(e) => setStartDate(e.target.value)}
                  />
                  <TextField
                    label="End Date"
                    type="date"
                    fullWidth
                    margin="normal"
                    InputLabelProps={{ shrink: true }}
                    value={endDate}
                    onChange={(e) => setEndDate(e.target.value)}
                  />
                </Box>
                
                <TextField
                  select
                  label="LLM Model"
                  fullWidth
                  margin="normal"
                  value={modelName}
                  onChange={(e) => setModelName(e.target.value)}
                >
                  {models.map((model) => (
                    <MenuItem key={model.value} value={model.value}>{model.label}</MenuItem>
                  ))}
                </TextField>
                
                <Autocomplete
                  multiple
                  options={analysts}
                  value={selectedAnalysts}
                  onChange={(event, newValue) => setSelectedAnalysts(newValue)}
                  isOptionEqualToValue={(option, value) => option.value === value.value}
                  renderInput={(params) => (
                    <TextField {...params} label="Analysts" fullWidth margin="normal" />
                  )}
                />
              </Grid>
              
              <Grid item xs={12} md={6}>
                <TextField
                  label="Initial Capital"
                  type="number"
                  fullWidth
                  margin="normal"
                  value={initialCapital}
                  onChange={(e) => setInitialCapital(Number(e.target.value))}
                  InputProps={{
                    startAdornment: '$',
                  }}
                />
                
                <TextField
                  label="Margin Requirement"
                  type="number"
                  fullWidth
                  margin="normal"
                  value={marginRequirement}
                  onChange={(e) => setMarginRequirement(Number(e.target.value))}
                  helperText="A value of 0.5 means 50% margin is required for short positions"
                  inputProps={{
                    min: 0,
                    max: 1,
                    step: 0.1,
                  }}
                />
                
                <FormControlLabel
                  control={
                    <Checkbox 
                      checked={isCrypto}
                      onChange={(e) => setIsCrypto(e.target.checked)}
                    />
                  }
                  label="Analyze cryptocurrency instead of stocks"
                />
              </Grid>
            </Grid>
            
            <Divider sx={{ my: 3 }} />
            
            <Box sx={{ display: 'flex', justifyContent: 'flex-end' }}>
              <Button
                variant="contained"
                onClick={handleRunBacktest}
                disabled={!tickers || !startDate || !endDate || !modelName || selectedAnalysts.length === 0 || isRunning}
                startIcon={isRunning ? <CircularProgress size={20} color="inherit" /> : <TimelineIcon />}
              >
                {isRunning ? 'Running...' : 'Run Backtest'}
              </Button>
            </Box>
            
            {isRunning && (
              <Alert severity="info" sx={{ mt: 3 }}>
                Every analyst runs on every business day in the range, so a backtest can take several minutes.
              </Alert>
            )}
            
            {error && (
              <Alert severity="error" sx={{ mt: 3 }}>
                {error}
              </Alert>
            )}
          </CardContent>
        </Card>
      ) : (
        <Box>
          <Box sx={{ borderBottom: 1, borderColor: 'divider', mb: 3 }}>
            <Tabs value={activeTab} onChange={handleChangeTab} aria-label="backtest results tabs">
              <Tab icon={<InsightsIcon />} label="Performance" />
              <Tab icon={<BarChartIcon />} label="Statistics" />
            </Tabs>
          </Box>
          
          {/* Performance Tab */}
          {activeTab === 0 && (
            <Box>
              <Card sx={{ mb: 3 }}>
                <CardContent>
                  <Typography variant="h6" gutterBottom>
                    Portfolio Performance
                  </Typography>
                  <Box sx={{ height: 400 }}>
                    <ResponsiveContainer width="100%" height="100%">
                      <AreaChart
                        data={results.performance}
                        margin={{ top: 10, right: 30, left: 0, bottom: 0 }}
                      >
                        <defs>
                          <linearGradient id="colorPortfolio" x1="0" y1="0" x2="0" y2="1">
                            <stop offset="5%" stopColor="#3f8cff" stopOpacity={0.8}/>
                            <stop offset="95%" stopColor="#3f8cff" stopOpacity={0}/>
                          </linearGradient>
                        </defs>
                        <XAxis dataKey="date" />
                        <YAxis 
                          domain={['dataMin - 1000', 'dataMax + 1000']}
                          tickFormatter={(value) => `$${value.toLocaleString()}`}
                        />
                        <CartesianGrid strokeDasharray="3 3" />
                        <Tooltip formatter={(value) => [`$${value.toLocaleString()}`]} />
                        <Legend />
                        <Area 
                          type="monotone" 
                          dataKey="portfolio" 
                          stroke="#3f8cff" 
                          fillOpacity={1} 
                          fill="url(#colorPortfolio)" 
                          name="Portfolio" 
                        />
                      </AreaChart>
                    </ResponsiveContainer>
                  </Box>
                </CardContent>
              </Card>
              
              <Grid container spacing={3}>
                <Grid item xs={12} md={6}>
                  <Card>
                    <CardContent>
                      <Typography variant="h6" gutterBottom>
                        Key Metrics
                      </Typography>
                      <Box sx={{ display: 'flex', flexDirection: 'column', gap: 1.5 }}>
                        <Box sx={{ display: 'flex', justifyContent: 'space-between' }}>
                          <Typography variant="body2" color="text.secondary">Total Return</Typography>
                          <Typography variant="body1" color={results.stats.totalReturn >= 0 ? 'success.main' : 'error.main'}>{formatNumber(results.stats.totalReturn, '%')}</Typography>
                        </Box>
                        <Box sx={{ display: 'flex', justifyContent: 'space-between' }}>
                          <Typography variant="body2" color="text.secondary">Sharpe Ratio</Typography>
                          <Typography variant="body1">{formatNumber(results.stats.sharpeRatio)}</Typography>
                        </Box>
                        <Box sx={{ display: 'flex', justifyContent: 'space-between' }}>
                          <Typography variant="body2" color="text.secondary">Sortino Ratio</Typography>
                          <Typography variant="body1">{formatNumber(results.stats.sortinoRatio)}</Typography>
                        </Box>
                        <Box sx={{ display: 'flex', justifyContent: 'space-between' }}>
                          <Typography variant="body2" color="text.secondary">Max Drawdown</Typography>
                          <Typography variant="body1" color="error.main">{formatNumber(results.stats.maxDrawdown, '%')}</Typography>
                        </Box>
                      </Box>
                    </CardContent>
                  </Card>
                </Grid>
              </Grid>
            </Box>
          )}
          
          {/* Statistics Tab */}
          {activeTab === 1 && (
            <Grid container spacing={3}>
              <Grid item xs={12} md={6}>
                <Card>
                  <CardContent>
                    <Typography variant="h6" gutterBottom>
                      Return Metrics
                    </Typography>
                    <Box sx={{ display: 'flex', flexDirection: 'column', gap: 2 }}>
                      <Box>
                        <Typography variant="subtitle2">Total Return</Typography>
                        <Box sx={{ mt: 1, height: 10, bgcolor: 'background.paper', borderRadius: 5, overflow: 'hidden' }}>
                          <Box 
                            sx={{ 
                              height: '100%', 
                              width: `${Math.min(100, Math.max(0, results.stats.totalReturn))}%`,
                              bgcolor: 'success.main',
                              borderRadius: 5
                            }} 
                          />
                        </Box>
                        <Box sx={{ display: 'flex', justifyContent: 'space-between', mt: 0.5 }}>
                          <Typography variant="body2" color="text.secondary">Portfolio</Typography>
                          <Typography variant="body2" color={results.stats.totalReturn >= 0 ? 'success.main' : 'error.main'}>{formatNumber(results.stats.totalReturn, '%')}</Typography>
                        </Box>
                      </Box>
                      
                      <Box>
                        <Typography variant="subtitle2">Risk-Adjusted Return</Typography>
                        <Box sx={{ display: 'flex', justifyContent: 'space-between', mt: 1 }}>
                          <Typography variant="body2" color="text.secondary">Sharpe Ratio</Typography>
                          <Typography variant="body2">{formatNumber(results.stats.sharpeRatio)}</Typography>
                        </Box>
                        <Box sx={{ display: 'flex', justifyContent: 'space-between' }}>
                          <Typography variant="body2" color="text.secondary">Sortino Ratio</Typography>
                          <Typography variant="body2">{formatNumber(results.stats.sortinoRatio)}</Typography>
                        </Box>
                      </Box>
                      
                      <Box>
                        <Typography variant="subtitle2">Drawdown</Typography>
                        <Box sx={{ display: 'flex', justifyContent: 'space-between', mt: 1 }}>
                          <Typography variant="body2" color="text.secondary">Max Drawdown</Typography>
                          <Typography variant="body2" color="error.main">{formatNumber(results.stats.maxDrawdown, '%')}</Typography>
                        </Box>
                      </Box>
                    </Box>
                  </CardContent>
                </Card>
              </Grid>
              
            </Grid>
          )}
          
          <Box sx={{ mt: 3, display: 'flex', justifyContent: 'flex-end' }}>
            <Button 
              variant="outlined" 
              onClick={() => setResults(null)}
            >
              New Backtest
            </Button>
          </Box>
        </Box>
      )}
    </Box>
  );
} 